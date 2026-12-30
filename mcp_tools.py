"""Bounded, read-only MCP clients. No credentials, contract text or logs on disk.

Endpoint documentation: https://agent.qcc.com/docs and https://mcp.pkulaw.com/docs
Transport: https://modelcontextprotocol.io/specification/2025-06-18/basic/transports
No URL, tool name, request header or free-form legal query comes from a model.
"""
import http.client
import json
import re
import socket
import ssl
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

QCC = "agent.qcc.com"
PKU = "apim-gateway.pkulaw.com"
SEARCH = "get_legal_article_search"
DETAIL = "get_legal_article_detail"
MATCH = "get_company_by_query"
REG = "get_company_registration_info"
RISK = "get_company_risk_scan"
FIND = "search_law_articles_by_keyword"
CHECK = "verify_law_citations"
_ROUTES = {
    SEARCH: (QCC, "/mcp/regulation/stream"),
    DETAIL: (QCC, "/mcp/regulation/stream"),
    MATCH: (QCC, "/mcp/company/stream"),
    REG: (QCC, "/mcp/company/stream"),
    RISK: (QCC, "/mcp/risk/stream"),
    FIND: (PKU, "/mcp-law/mcp"),
    CHECK: (PKU, "/pku_citation_validator/mcp"),
}
_MAX = 2 * 1024 * 1024
_VERSIONS = ("2025-06-18", "2025-03-26", "2025-11-25")
_PROBES = {
    "qcc": (("法律法规", (SEARCH, DETAIL)), ("企业登记", (MATCH, REG)), ("风险扫描", (RISK,))),
    "pkulaw": (("法条检索", (FIND,)), ("引用核验", (CHECK,))),
}
_TOOL_LABELS = {SEARCH: "法条检索", DETAIL: "条文详情", MATCH: "主体识别", REG: "工商登记",
                RISK: "风险扫描", FIND: "法条检索", CHECK: "引用核验"}


class MCPError(Exception):
    """Only constant, safe messages can leave this module."""


class _SessionRequired(MCPError):
    """Only the first discovery request may negotiate a session and try again."""


def _check_error(code, detail):
    # Inspect only to classify failures. The server's message may contain secrets.
    if str(code) == "401" or re.search(r"unauthori[sz]ed|invalid (?:api[ _-]?key|token)|鉴权失败|凭证无效", detail, re.I):
        raise MCPError("凭证未通过验证")
    if str(code) == "403" or re.search(r"forbidden|permission denied|无权限|未授权|未开通", detail, re.I):
        raise MCPError("访问受限，请核对服务授权")
    if re.search(r"session[ _-]?id|missing session|session (?:is )?required|not (?:yet )?initiali[sz]ed|"
                 r"initiali[sz](?:e|ation) (?:first|required)|先初始化|未初始化|会话标识", detail, re.I):
        raise _SessionRequired("服务要求建立 MCP 会话")
    if str(code) == "-32601":
        raise MCPError("该端点不支持所需方法")
    raise MCPError("服务未接受 MCP 请求")


def _frames(response, deadline):
    """Read JSON or SSE without waiting for the server to close its SSE stream."""
    content_type = response.getheader("Content-Type", "").split(";")[0].strip().lower()
    if content_type != "text/event-stream":
        raw = response.read(_MAX + 1)
        if len(raw) > _MAX:
            raise MCPError("返回过大")
        yield json.loads(raw)
        return
    total, fields = 0, []
    while time.monotonic() < deadline:
        line = response.readline(_MAX - total + 1)
        total += len(line)
        if total > _MAX:
            raise MCPError("返回过大")
        value = line.rstrip(b"\r\n")
        if value.startswith(b"data:"):
            fields.append(value[5:].lstrip(b" "))
        elif not value and fields:
            raw, fields = b"\n".join(fields), []
            if raw.strip() not in (b"", b"[DONE]"):
                yield json.loads(raw)
        if not line:
            return


def _reply(response, ident, deadline):
    for payload in _frames(response, deadline):
        for msg in payload if isinstance(payload, list) else [payload]:
            if not isinstance(msg, dict) or "method" in msg:
                continue
            response_id = msg.get("id")
            if response_id is not None and str(response_id) != str(ident):
                continue
            if isinstance(msg.get("error"), dict):
                _check_error(msg["error"].get("code"), str(msg["error"].get("message", ""))[:512])
            if response_id is None:
                continue
            if msg.get("jsonrpc") != "2.0" or "error" in msg or not isinstance(msg.get("result"), dict):
                raise MCPError("MCP 调用失败")
            return msg["result"]
    raise MCPError("未收到匹配的 MCP 响应")


def _decode(result):
    if result.get("isError"):
        raise MCPError("查询未完成，请检查权限或积分")
    if isinstance(result.get("structuredContent"), (dict, list)) and result["structuredContent"]:
        return result["structuredContent"]
    data = []
    parts = result.get("content") or []
    if not isinstance(parts, list):
        raise MCPError("工具响应格式有变化")
    for part in parts:
        if not isinstance(part, dict) or part.get("type") != "text":
            continue
        text = str(part.get("text", "")).strip()
        if text.startswith("```") and text.endswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text[:-3], flags=re.I)
        try:
            data.append(json.loads(text))
        except ValueError:
            continue  # Never infer a verified finding from unstructured prose.
    if not data:
        raise MCPError("未收到结构化数据")
    return data[0] if len(data) == 1 else data


class _Client:
    """One request-scoped session per endpoint, no redirects or paid retries."""

    def __init__(self, route, credential, deadline):
        self.host, self.path = route
        token = re.sub(r"^(?:Authorization\s*:\s*)?Bearer\s+", "", credential.strip(), flags=re.I)
        if not token or token.lower() == "bearer":
            raise MCPError("未填写凭证，未连接")
        if not re.fullmatch(r"[!-~]{1,8192}", token) or "://" in token or token.startswith("{"):
            raise MCPError("请检查凭证格式")
        self.headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream",
                        "Content-Type": "application/json", "User-Agent": "SignCheck/1.0"}
        self.sequence = 0
        self.deadline = deadline
        self.tools = {}

    def _request(self, method, params=None, notify=False):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise MCPError("查询超时")
        self.sequence += 1
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            payload["id"] = self.sequence
        connection = http.client.HTTPSConnection(self.host, timeout=min(10, remaining))
        try:
            body = json.dumps(payload, ensure_ascii=False).encode()
            connection.request("POST", self.path, body, self.headers)
            with connection.getresponse() as res:
                if res.status == 401:
                    raise MCPError("凭证未通过验证（401）")
                if res.status == 403:
                    raise MCPError("访问受限，请核对服务授权（403）")
                if res.status == 429:
                    raise MCPError("请求过于频繁（429）")
                if method == "tools/list" and res.status in (400, 404, 409, 428):
                    _check_error(res.status, res.read(4096).decode("utf-8", "replace"))
                if not 200 <= res.status < 300:
                    raise MCPError(f"MCP 服务暂不可用（HTTP {res.status}）")
                if notify:
                    return
                if method == "initialize":
                    session = res.getheader("Mcp-Session-Id")
                    if session:
                        if not re.fullmatch(r"[!-~]{1,2048}", session):
                            raise MCPError("无效的会话标识")
                        self.headers["Mcp-Session-Id"] = session
                return _reply(res, self.sequence, self.deadline)
        except ssl.SSLCertVerificationError:
            raise MCPError("TLS 证书校验失败，请检查系统时间与证书") from None
        except ssl.SSLError:
            raise MCPError("TLS 握手失败") from None
        except socket.gaierror:
            raise MCPError("域名解析失败，请检查网络或 DNS") from None
        except (socket.timeout, TimeoutError):
            raise MCPError("网络连接超时") from None
        except (OSError, http.client.HTTPException):
            raise MCPError("网络连接失败，请检查网络或代理") from None
        except (ValueError, RecursionError):
            raise MCPError("MCP 响应格式异常") from None
        finally:
            connection.close()

    def initialize(self):
        # Like the official QCC and PKULaw CLIs, discover tools directly first.
        # A session-only server can explicitly request the normal MCP handshake.
        try:
            result = self._request("tools/list")
        except _SessionRequired:
            result = self._request("initialize", {
                "clientInfo": {"name": "signcheck-review", "version": "1.0"},
                "capabilities": {}, "protocolVersion": _VERSIONS[0]})
            version = result.get("protocolVersion")
            if version not in _VERSIONS:
                raise MCPError("请检查 MCP 协议版本")
            self.headers["MCP-Protocol-Version"] = version
            self._request("notifications/initialized", notify=True)
            result = self._request("tools/list")
        for page in range(4):
            if not isinstance(result.get("tools"), list):
                raise MCPError("未能读取 MCP 工具清单")
            for node in result["tools"]:
                if not isinstance(node, dict) or not isinstance(node.get("name"), str):
                    continue
                if _ROUTES.get(node["name"]) == (self.host, self.path) and isinstance(node.get("inputSchema", {}), dict):
                    self.tools[node["name"]] = node.get("inputSchema") or {}
            cursor = result.get("nextCursor")
            if not isinstance(cursor, str) or not cursor or page == 3:
                break
            result = self._request("tools/list", {"cursor": cursor})

    def close(self):
        if "Mcp-Session-Id" in self.headers:
            connection = http.client.HTTPSConnection(self.host, timeout=2)
            try:
                connection.request("DELETE", self.path, headers=self.headers)
                connection.getresponse().close()
            except (OSError, http.client.HTTPException):
                pass
            finally:
                connection.close()
        self.headers.clear()


def _value(row, *names):
    for name in names:
        value = row.get(name)
        if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip():
            return str(value).strip()
    return ""


def _params(tool, schema, data):
    """Resolve the names of QCC fields via tools/list. Never invent required values."""
    required = schema.get("required", [])
    props = schema.get("properties", {})
    if (not isinstance(props, dict) or not all(isinstance(v, dict) for v in props.values()) or
            not isinstance(required, list) or not all(isinstance(v, str) for v in required)):
        raise MCPError("工具参数定义无效")
    if tool not in (SEARCH, DETAIL):
        params = data
    else:
        params = {}
        aliases = {
            "keyword": ("keyword", "keywords", "searchkey", "query", "fulltext", "searchword",
                        "key", "text", "articlekeyword", "querytext", "searchkeyword", "fulltextkeyword"),
            "title": ("lawname", "regulationname", "regulationtitle", "lawtitle", "title",
                      "law", "statutename", "regulation", "name", "regulationfullname", "lawfullname"),
            "article": ("articleno", "articlenumber", "articlenum", "article", "clauseno",
                        "provisionno", "number", "ordinal", "articleindex", "provisionnumber"),
        }
        hints = {"keyword": "关键词|关键字|检索词", "title": "法规名|法律名|法名|法规标题", "article": "条号|条文序号|条款号"}
        for key, val in data.items():
            names = list(dict.fromkeys(required + list(props)))
            name = next((p for p in names if p in props and p.replace("_", "").lower() in aliases[key]), None)
            if name is None:
                name = next((p for p in names if p in props and p not in params and
                             re.search(hints[key], str(props[p].get("description", "")))), None)
            if not name or name in params:
                raise MCPError("企查查参数格式有变化")
            kind = props[name].get("type")
            if kind == "array":
                val = [val]
            elif key == "article" and kind in ("integer", "number"):
                val = int(re.search(r"\d+", val).group())
            params[name] = val
    if not set(required).issubset(params):
        raise MCPError("工具缺少必要参数")
    return params


class _Pool:
    def __init__(self, config):
        self.keys = {QCC: config.get("QCC_API_KEY") or "", PKU: config.get("PKULAW_TOKEN") or ""}
        self.clients, self.calls = {}, []
        self.errors = {}
        self.deadline = time.monotonic() + 48

    def discover(self, tool):
        route = _ROUTES[tool]
        if route in self.errors:
            raise MCPError(self.errors[route])
        if route not in self.clients:
            client = _Client(route, self.keys[route[0]], self.deadline)
            self.clients[route] = client
            try:
                client.initialize()
            except MCPError as exc:
                self.errors[route] = str(exc)
                raise
        return self.clients[route]

    def get(self, tool):
        client = self.discover(tool)
        if tool not in client.tools:
            raise MCPError("清单缺少" + _TOOL_LABELS[tool] + "，请核对工具权限")
        return client

    def call(self, tool, **data):
        client = self.get(tool)
        args = _params(tool, client.tools[tool], data)
        self.calls.append(tool)
        return _decode(client._request("tools/call", {"name": tool, "arguments": args}))

    def close(self):
        for client in self.clients.values():
            client.close()


def probe(config, provider):
    """Validate listed capabilities only. No tools/call, contract data or company names."""
    pool = _Pool(config)
    try:
        groups = _PROBES.get(provider)
        if not groups:
            return {"ok": False, "message": "不支持的连接"}
        host = QCC if provider == "qcc" else PKU
        if not pool.keys[host].strip():
            return {"ok": False, "message": "未填写凭证，未连接。"}
        notes = []
        complete = True
        for label, tools in groups:
            try:
                client = pool.discover(tools[0])
                missing = [_TOOL_LABELS[t] for t in tools if t not in client.tools]
                if missing:
                    complete = False
                    notes.append(label + "清单缺少" + "、".join(missing) + "，请核对权限")
                else:
                    notes.append(label + "已发现所需工具")
            except MCPError as exc:
                complete = False
                notes.append(label + " " + str(exc))
        return {"ok": complete, "message": "。".join(notes) +
                "。仅检查工具清单，未执行查询。即使发现工具，也不能确认凭证有效或有调用权限。"}
    finally:
        pool.close()


def _records(data, depth=0):
    """Accept both the providers' direct records and their nested result wrappers."""
    if depth > 8:
        return
    if isinstance(data, list):
        for row in data[:150]:
            yield from _records(row, depth + 1)
    elif isinstance(data, dict):
        yield data
        for key, child in data.items():
            if key not in ("input", "arguments", "user_law", "answer_law", "candidates", "query", "入参"):
                yield from _records(child, depth + 1)
    elif isinstance(data, str) and data.lstrip().startswith(("{", "[")):
        try:
            yield from _records(json.loads(data), depth + 1)
        except (ValueError, RecursionError):
            return


def _article(value):
    s = value.strip().removeprefix("第").removesuffix("条")
    if re.fullmatch("[1-9][0-9]{0,3}", s):
        return "第" + s + "条"
    if not re.fullmatch(r"(?:[一二三四五六七八九]千)?零?(?:[一二三四五六七八九]百)?零?"
                        r"(?:[一二三四五六七八九]?十)?[一二三四五六七八九]?", s):
        return ""
    total = digit = 0
    units = {"十": 10, "百": 100, "千": 1000}
    for char in s:
        if char in units:
            total += (digit or 1) * units[char]
            digit = 0
        else:
            digit = "零一二三四五六七八九".index(char)
    return f"第{total + digit}条" if total + digit else ""


def _ref(row):
    title = _value(row, "所属法规名称", "法规名称", "law_title", "law_name", "title", "lawTitle", "标题", "法规标题")
    title = re.sub(r"[（(]\d{4}(?:年)?(?:修订|修正|修正本|修改)[）)]$", "", title.strip("《》"))
    number = _value(row, "条号", "法条序号", "article_number", "article_no", "articleNo", "articleNumber", "article_num", "article")
    return title, _article(number)


def _source_url(row, vendor):
    url = _value(row, "引用链接", "法宝链接", "url", "link", "source_url", "pkulaw_url", "law_url", "article_url", "href")
    if not url or len(url) > 1500 or re.search(r"[\s\\<>\"']", url):
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or len(parts.path) < 3:
        return ""
    domains = ("legal.qcc.com", "www.qcc.com") if vendor == QCC else ("www.pkulaw.com", "www.pkulaw.cn", "pkulaw.com")
    if parts.netloc.lower() not in domains:
        return ""
    return urlunsplit(("https", *parts[1:]))


def _valid_time(timestamp):
    try:
        today = datetime.now(timezone(timedelta(hours=8))).date()
        return date.fromisoformat(timestamp[:10].replace("/", "-")) <= today
    except ValueError:
        return False


def _text(row):
    return _value(row, "条文正文", "法条原文", "article_text", "article_content", "content",
                  "full_text", "original_text", "original_content", "text")


def _effective(row):
    return _value(row, "时效性", "timeliness", "effect_status", "validity", "valid_status")


def _text_key(text):
    # QCC may prepend an editorial heading, PKULaw may prepend the article number.
    cleaned = re.sub(r"\s+", "", text)
    return re.sub(r"^(?:第[一二三四五六七八九千百十零0-9]+条)?(?:【[^】]{1,60}】)?", "", cleaned)


def _conflicting(ref, verified, *sources):
    """A conflicting complete current text is not resolved by picking a provider."""
    for payload in sources:
        for row in _records(payload):
            text = _text(row)
            if (_ref(row) == ref and _effective(row) == "现行有效" and len(text) >= 6
                    and not text.endswith(("…", "...")) and _text_key(text) != _text_key(verified["text"])):
                return True
    return False


def _verified(ref, response, vendor):
    """The API taking only a title and article does not verify AI-generated quotes.
    Admit only an exact match to current source text and a traceable clause ID."""
    root = list(_records(response))
    if vendor == QCC and any("法条列表" in row for row in root):
        return None  # a search hit is not a detail
    if vendor == PKU:
        checks = [entry for item in root if isinstance(item.get("checks"), list)
                  for entry in item["checks"] if isinstance(entry, dict)]
        root = []
        for item in checks:
            match = _value(item, "match_status", "match", "status", "match_result")
            if match != "matched" or item.get("candidates"):
                continue
            for row in _records(item):
                merged = {**item, **row}
                locate = _value(merged, "location_status", "locate_status", "locate", "location", "article_status")
                if locate == "located" and not merged.get("candidates"):
                    root.append(merged)
    found = []
    for row in root:
        if _ref(row) != ref:
            continue
        text = _text(row)
        url = _source_url(row, vendor)
        effect = _effective(row)
        start = _value(row, "施行日期", "implement_date", "implementation_date", "effective_date", "execute_date")
        article_id = _value(row, "法条ID", "article_id", "articleId", "clause_id")
        if vendor == PKU and url.endswith("#tiao_" + ref[1][1:-1]):
            article_id = url
        if (effect != "现行有效" or not _valid_time(start) or not article_id or not url or
                not 6 <= len(text) <= 10000 or text.endswith(("…", "..."))):
            continue
        prefix = re.match(r"^(第[一二三四五六七八九千百十零0-9]+条)", text)
        if prefix and _article(prefix.group()) != ref[1]:
            continue
        found.append({"title": ref[0], "article": ref[1], "text": text,
                      "source": "企查查" if vendor == QCC else "北大法宝", "url": url, "verified": True,
                      "status": "已核对条文原文 · 现行有效 · " + start[:10] + " 施行"})
    if found and len({x["text"] for x in found}) == 1:
        return found[0]
    return None


def _candidates(data, valid_titles):
    refs = []
    for row in _records(data):
        ref = _ref(row)
        if ref[0] in valid_titles and ref[1] and ref not in refs:
            refs.append(ref)
            if len(refs) == 2:
                break
    return refs


def law_lookup(config, query, refs):
    """One search, up to two direct articles, one fallback search/verification batch."""
    from review_ai import LAW_QUERIES, LAW_TITLES
    pool = _Pool(config)
    result = {"calls": pool.calls, "evidence": [], "message": "未取得可核对的法律依据，引用待核实。"}
    if query not in LAW_QUERIES:
        result["message"] = "未匹配公开检索词，没有发送法律查询。"
        return result
    if not any(pool.keys.values()):
        result["message"] = "未配置法律服务凭证，未核实法条。"
        return result
    targets = _candidates(refs, LAW_TITLES)
    verified, failures, conflicts = {}, [], set()

    def attempt(tool, **kw):
        try:
            return pool.call(tool, **kw)
        except MCPError as exc:
            msg = ("企查查" if _ROUTES[tool][0] == QCC else "北大法宝") + " " + str(exc)
            if msg not in failures:
                failures.append(msg)
            return None

    try:
        candidates, details = [], {}
        search = fallback_result = None
        if pool.keys[QCC]:
            search = attempt(SEARCH, keyword=query)
            candidates = _candidates(search, LAW_TITLES)
            targets = targets or candidates
            for ref in targets:
                detail = details[ref] = attempt(DETAIL, title=ref[0], article=ref[1])
                checked = _verified(ref, detail, QCC)
                if checked and _conflicting(ref, checked, search):
                    conflicts.add(ref)
                elif checked:
                    verified[ref] = checked
        pending = [key for key in targets if key not in verified]
        if pool.keys[PKU] and (pending or not targets):
            if not candidates:
                kwargs = {"fulltext": query, "page_size": 5}
                if len({ref[0] for ref in pending}) == 1:
                    kwargs["title"] = pending[0][0]
                fallback_result = attempt(FIND, **kwargs)
                if not targets:
                    targets = pending = _candidates(fallback_result, LAW_TITLES)
            if pending:
                batch = [{"law_title": title, "article_number": num[1:-1]} for title, num in pending]
                reply = attempt(CHECK, user_law=batch, answer_law=[])
                for ref in pending:
                    checked = _verified(ref, reply, PKU)
                    if checked and _conflicting(ref, checked, search, details.get(ref), fallback_result):
                        conflicts.add(ref)
                    elif checked:
                        verified[ref] = checked
        for title, num in targets:
            status = ("原文存在冲突，请人工核实" if (title, num) in conflicts else
                      "待核实，缺少可确认的现行条文原文或来源")
            result["evidence"].append(verified.get((title, num), {
                "title": title, "article": num, "text": "", "source": "", "url": "",
                "verified": False, "status": status}))
        if targets:
            result["message"] = f"已核对 {len(verified)}/{len(targets)} 条原文，具体适用条件仍需判断。"
        if failures:
            result["message"] += " ".join(failures)
        return result
    finally:
        pool.close()


def _company_name(row):
    return _value(row, "企业名称", "公司名称", "企业全称", "名称", "主体名称", "companyName", "name")


def _same_name(left, right):
    def norm(value):
        return value.replace("（", "(").replace("）", ")")
    return norm(left) == norm(right)


def company_lookup(config, name):
    """Called only after explicit single-company consent in api.dispatch."""
    pool = _Pool(config)
    result = {"ok": False, "calls": pool.calls, "name": "", "registration": "", "risks": [], "message": ""}
    if (not isinstance(name, str) or not re.fullmatch(
            r"[\u3400-\u9fffA-Za-z0-9（）()·&-]{2,90}(公司|合伙企业|事务所|经营部|商行|中心|工作室|合作社|厂|店)", name)
            or re.search(r"\d{7,}", name)):
        result["message"] = "请核对本次授权的一家企业登记全称。"
        return result
    result["name"] = name
    try:
        matches = [row for row in _records(pool.call(MATCH, searchKey=name))
                   if _same_name(_company_name(row), name)]
        if len(matches) != 1:
            result["message"] = "未能唯一匹配登记全称，未查询登记和风险。请核实名称后重新授权。"
            return result
        candidate_code = _value(matches[0], "统一社会信用代码", "creditCode")
        entries = [row for row in _records(pool.call(REG, searchKey=name))
                   if _same_name(_company_name(row), name) and _value(row, "登记状态", "经营状态", "status")]
        if len(entries) != 1:
            result["message"] = "登记结果未能确认同一企业，未继续查询。"
            return result
        company = entries[0]
        code = _value(company, "统一社会信用代码", "creditCode")
        if candidate_code and code and candidate_code != code:
            result["message"] = "登记代码不一致，未继续查询。"
            return result
        status = _value(company, "登记状态", "经营状态", "status")
        result["registration"] = "登记状态 " + status[:50] + (" · 统一社会信用代码 " + code[:18] if code else "")
        factors = [row for row in _records(pool.call(RISK, searchKey=name))
                   if _same_name(_company_name(row), name) and isinstance(row.get("风险因子扫描"), list)]
        if len(factors) != 1 or not factors[0]["风险因子扫描"]:
            result["message"] = "已获取登记信息，风险扫描结果待核实。"
            return result
        seen, hits = set(), []
        for row in factors[0]["风险因子扫描"]:
            if not isinstance(row, dict):
                raise MCPError("扫描结果存在缺项")
            title, count = _value(row, "风险因子"), _value(row, "条目数")
            if not title or title in seen or not re.fullmatch(r"[0-9]{1,12}", count):
                raise MCPError("扫描结果存在缺项")
            seen.add(title)
            if int(count):
                hits.append(f"{title[:30]} {count} 条")
        result.update(ok=True, risks=hits or ["本次扫描的项目均未发现记录，不涵盖其他事项。"], message=(
            f"企查查 · {datetime.now(timezone(timedelta(hours=8))).date()} · 扫描 {len(seen)} 项，其中 {len(hits)} 项有记录。"
            "仅为记录数量，不代表是否违约。"))
    except MCPError as e:
        result["message"] = "企查查核查未完成。" + str(e)
    finally:
        pool.close()
    return result

