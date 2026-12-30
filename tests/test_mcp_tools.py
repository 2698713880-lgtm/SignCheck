"""Run locally with python3 -B -m unittest discover -s tests. No network or keys."""
import io
import json
import socket
import ssl
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mcp_tools as m

CONFIG = {"QCC_API_KEY": "fixture-q", "PKULAW_TOKEN": "Bearer fixture-p"}
TITLE = "中华人民共和国民法典"
QUERY = "出租人 维修义务"
REFS = [{"title": TITLE, "article": f"第{n}条"} for n in (712, 713)]
NAME = "试验云杉股份有限公司"


def clause(number="第七百一十二条", **fields):
    return {"所属法规名称": TITLE, "条号": number, "法条ID": "fake",
            "条文正文": "用于适配器单测的虚构文本。", "施行日期": "2020-12-31",
            "时效性": "现行有效", "引用链接": "http://legal.qcc.com/regulation/fixture/2", **fields}


def pku_item(**fields):
    return {"match_status": "matched", "locate_status": "located", "law_title": TITLE,
            "article_number": "713", "article_text": "用于法宝核对的虚构文本。",
            "implement_date": "2020-12-31", "timeliness": "现行有效",
            "url": "https://www.pkulaw.com/chl/fixture.html#tiao_713", **fields}


class FakeResponse(io.BytesIO):
    def __init__(self, value=None, status=200, headers=None):
        super().__init__(value if isinstance(value, bytes) else json.dumps(value).encode())
        self.status = status
        self.headers = headers or {}

    def getheader(self, key, default=None):
        return self.headers.get(key, default)


class Transport(unittest.TestCase):
    def setUp(self):
        self.patcher = patch("mcp_tools.http.client.HTTPSConnection")
        self.connect = self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.socket = self.connect.return_value
        self.frames = []
        self.socket.request.side_effect = lambda method, url, body=None, headers=None: self.frames.append(
            (method, url, json.loads(body) if body else None, dict(headers)))

    def test_session_and_stream(self):
        def rpc(i, obj):
            return {"jsonrpc": "2.0", "id": i, "result": obj}
        stream = (b": ping\r\n\r\ndata: {\"jsonrpc\":\"2.0\",\"method\":\"progress\"}\n\n" +
                  b"data: " + json.dumps(rpc("4", {"tools": [{"name": m.SEARCH, "inputSchema":
                             {"properties": {"keywords": {"type": "array"}}}}]})).encode() + b"\n\n")
        self.socket.getresponse.side_effect = [
            FakeResponse(b"Missing session ID", status=400),
            FakeResponse(rpc(2, {"protocolVersion": "2025-06-18"}), headers={"Mcp-Session-Id": "session"}),
            FakeResponse(status=202),
            FakeResponse(stream, headers={"Content-Type": "text/event-stream; charset=utf-8"}),
            FakeResponse(rpc("5", {"content": [{"type": "text", "text": '{"法条列表": []}'}]})),
            FakeResponse(status=204)]
        pool = m._Pool(CONFIG)
        self.assertEqual(pool.call(m.SEARCH, keyword=QUERY), {"法条列表": []})
        pool.close()
        for req in self.frames:
            self.assertEqual(req[1], "/mcp/regulation/stream")
            self.assertEqual(req[3]["Authorization"], "Bearer fixture-q")
        self.assertEqual([f[2]["method"] for f in self.frames[:-1]],
                         ["tools/list", "initialize", "notifications/initialized", "tools/list", "tools/call"])
        self.assertNotIn("id", self.frames[2][2])
        self.assertEqual(self.frames[4][2]["params"]["arguments"], {"keywords": [QUERY]})
        self.assertEqual(self.frames[4][3]["Mcp-Session-Id"], "session")
        self.assertEqual(self.frames[5][0], "DELETE")

    def test_rejected_no_secret_echo_no_redirect(self):
        for code in (302, 401, 403, 500):
            self.socket.getresponse.return_value = FakeResponse("fixture-q", status=code)
            reply = m.probe(CONFIG, "qcc")
            self.assertFalse(reply["ok"])
            self.assertNotIn("fixture", str(reply))
        self.assertEqual(len(self.frames), 4 * 3)
        self.assertTrue(all(f[2]["method"] == "tools/list" for f in self.frames))

    def test_stateless_probe_never_executes_tools(self):
        # Both official CLIs support stateless discovery, without tools/call.
        replies = []
        for method in (m.FIND, m.CHECK):
            replies.append(FakeResponse({"id": "1", "jsonrpc": "2.0", "result": {"tools": [{"name": method}]}}))
        self.socket.getresponse.side_effect = replies
        reply = m.probe(CONFIG, "pkulaw")
        self.assertTrue(reply["ok"])
        self.assertIn("不能确认凭证有效", reply["message"])
        self.assertEqual([f[2]["method"] for f in self.frames], ["tools/list", "tools/list"])
        self.assertTrue(all(f[3]["Authorization"] == "Bearer fixture-p" for f in self.frames))

    def test_missing_tool_and_http_auth_are_distinct(self):
        self.socket.getresponse.side_effect = [
            FakeResponse({"id": 1, "jsonrpc": "2.0", "result": {"tools": [{"name": m.SEARCH}]}}),
            FakeResponse("fixture-q", status=401),
            FakeResponse({"id": "1", "jsonrpc": "2.0", "result": {"tools": [{"name": m.RISK}]}})]
        result = m.probe(CONFIG, "qcc")
        self.assertFalse(result["ok"])
        for part in ("法律法规清单缺少条文详情", "企业登记 凭证未通过验证", "风险扫描已发现所需工具"):
            self.assertIn(part, result["message"])
        self.assertNotIn("fixture", result["message"])
        self.assertEqual([f[2]["method"] for f in self.frames], ["tools/list"] * 3)

    def test_network_errors_do_not_suggest_replacing_credentials(self):
        self.socket.getresponse.side_effect = [
            socket.gaierror("fixture-q"), ssl.SSLCertVerificationError("fixture-q"), socket.timeout("fixture-q")]
        result = m.probe(CONFIG, "qcc")
        self.assertFalse(result["ok"])
        for detail in ("域名解析失败", "证书校验失败", "连接超时"):
            self.assertIn(detail, result["message"])
        self.assertNotIn("fixture", result["message"])
        self.assertEqual(len(self.frames), 3)

    def test_rpc_session_hint_only_negotiates_during_discovery(self):
        def needs_session(ident):
            return FakeResponse({"id": ident, "jsonrpc": "2.0",
                                 "error": {"code": -32000, "message": "Server not initialized fixture-q"}})
        self.socket.getresponse.side_effect = [
            needs_session("1"),
            FakeResponse({"id": "2", "jsonrpc": "2.0", "result": {"protocolVersion": "2025-03-26"}}),
            FakeResponse(status=202),
            FakeResponse({"id": 4, "jsonrpc": "2.0", "result": {"tools": [{"name": m.RISK}]}}),
            needs_session(5)]
        pool = m._Pool(CONFIG)
        with self.assertRaises(m.MCPError) as error:
            pool.call(m.RISK, searchKey=NAME)
        self.assertNotIn("fixture", str(error.exception))
        self.assertEqual(pool.calls, [m.RISK])
        self.assertEqual([f[2]["method"] for f in self.frames].count("tools/call"), 1)
        self.assertEqual(len(self.frames), 5)

    def test_unconfigured_domain_and_law_allowlist(self):
        self.assertEqual(m.law_lookup(CONFIG, NAME, REFS)["calls"], [])
        self.assertEqual(m.law_lookup({}, QUERY, REFS)["calls"], [])
        self.assertEqual(m.company_lookup(CONFIG, NAME + "\n附文")["calls"], [])
        self.assertFalse(m.probe(CONFIG, "https://test.invalid")["ok"])
        self.assertFalse(m.probe({}, "qcc")["ok"])
        self.assertFalse(m.probe({"PKULAW_TOKEN": "Bearer "}, "pkulaw")["ok"])
        self.assertFalse(m.probe({"PKULAW_TOKEN": "token\nX-Other: bad"}, "pkulaw")["ok"])
        self.connect.assert_not_called()

    def test_error_frames_do_not_leak(self):
        with self.assertRaises(m.MCPError):
            m._decode({"isError": True, "content": [{"type": "text", "text": "secret"}]})
        self.assertEqual(m._decode({"structuredContent": {"data": [10]}}), {"data": [10]})

    def test_qcc_schema(self):
        schema = {"properties": {"regulationName": {"type": "string"}, "articleNo": {"type": "integer"}}}
        self.assertEqual(m._params(m.DETAIL, schema, REFS[0]), {"regulationName": TITLE, "articleNo": 712})


class Flow(unittest.TestCase):
    def setUp(self):
        self.inputs = []
        self.responses = {}

        def fake(pool, method, **kwargs):
            pool.calls.append(method)
            self.inputs.append(kwargs)
            value = self.responses[method].pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        self.patch = patch.object(m._Pool, "call", fake)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_primary_matches_normalized_numbers_and_stops(self):
        self.responses = {m.SEARCH: [{"法条列表": [clause(), clause("第七百一十三条")]}],
                          m.DETAIL: [{"法条详情": clause()}, {"法条详情": clause("第七百一十三条")}]}
        result = m.law_lookup(CONFIG, QUERY, [])
        self.assertEqual(result["calls"], [m.SEARCH, m.DETAIL, m.DETAIL])
        self.assertEqual([r["verified"] for r in result["evidence"]], [True, True])
        self.assertEqual(result["evidence"][0]["url"], "https://legal.qcc.com/regulation/fixture/2")

    def test_partial_fallback_only_for_unverified(self):
        self.responses = {m.SEARCH: [{"法条列表": [clause()]}],
                          m.DETAIL: [{"法条详情": clause()}, {"法条详情": clause("第七百一十三条", 时效性="已失效")}],
                          m.CHECK: [{"checks": [pku_item()]}]}
        result = m.law_lookup(CONFIG, QUERY, REFS)
        self.assertEqual([r["source"] for r in result["evidence"]], ["企查查", "北大法宝"])
        self.assertEqual(self.inputs[-1], {"user_law": [{"law_title": TITLE, "article_number": "713"}], "answer_law": []})
        self.assertNotIn(m.FIND, result["calls"])

    def test_pku_uncertain_kept_unverified(self):
        self.responses = {m.FIND: [{"items": [pku_item()]}], m.CHECK: [{"checks": [pku_item(match_status="uncertain")]}]}
        r = m.law_lookup({"PKULAW_TOKEN": "fixture"}, QUERY, [])
        self.assertEqual(r["calls"], [m.FIND, m.CHECK])
        self.assertFalse(r["evidence"][0]["verified"])
        self.assertFalse(r["evidence"][0]["text"])

    def test_reject_partial_future_and_wrong_records(self):
        for row in (clause("第713条"), clause(条文正文=""), clause(时效性="已废止"),
                    clause(法条ID=""), clause(引用链接="https://legal.qcc.com@fake.invalid/a"),
                    clause(施行日期=(date.today() + timedelta(days=5)).isoformat()),
                    clause(条文正文="第六百一十条 这是其他条文。")):
            self.assertIsNone(m._verified((TITLE, "第712条"), row, m.QCC))

    def test_outage_no_repeat_no_secret_echo(self):
        self.responses = {m.SEARCH: [m.MCPError("查询失败")], m.DETAIL: [m.MCPError("查询失败")]}
        refs = [{"title": "测试有限公司", "article": "第23条"}, REFS[0]]
        r = m.law_lookup({"QCC_API_KEY": "fixture"}, QUERY, refs)
        self.assertNotIn("有限公司", str(self.inputs))
        self.assertEqual(r["calls"], [m.SEARCH, m.DETAIL])
        self.assertFalse(r["evidence"][0]["verified"])

    def test_no_verification_if_sources_conflict(self):
        self.responses = {m.SEARCH: [{"法条列表": [clause("第713条")]}],
                          m.DETAIL: [{"法条详情": clause("第713条", 条文正文="本条内容与检索结果存在差异。")}],
                          m.CHECK: [{"checks": [pku_item()]}]}
        result = m.law_lookup(CONFIG, QUERY, REFS[1:])
        self.assertFalse(result["evidence"][0]["verified"])
        self.assertIn("冲突", result["evidence"][0]["status"])

    def test_no_guessing_company(self):
        self.responses = {m.MATCH: [[{"企业名称": "云杉股份有限公司"}],
                                    [{"企业名称": NAME}, {"企业名称": NAME}]]}
        for _ in range(2):
            r = m.company_lookup(CONFIG, NAME)
            self.assertFalse(r["ok"])
            self.assertEqual(r["calls"], [m.MATCH])

    def test_single_company_only(self):
        self.responses = {
            m.MATCH: [{"候选主体": [{"企业名称": NAME}]}],
            m.REG: [{"企业名称": NAME, "登记状态": "存续", "统一社会信用代码": "00"}],
            m.RISK: [{"企业名称": NAME, "风险因子扫描": [
                {"风险因子": "立案信息", "条目数": 2}, {"风险因子": "失信信息", "条目数": 0}]}]}
        r = m.company_lookup(CONFIG, NAME)
        self.assertTrue(r["ok"])
        self.assertEqual(r["calls"], [m.MATCH, m.REG, m.RISK])
        self.assertEqual(self.inputs, [{"searchKey": NAME}] * 3)
        self.assertEqual(r["risks"], ["立案信息 2 条"])

    def test_wrong_company_or_code_stops(self):
        self.responses = {m.MATCH: [{"企业名称": NAME, "统一社会信用代码": "1"}],
                          m.REG: [{"企业名称": NAME, "登记状态": "存续", "统一社会信用代码": "2"}]}
        r = m.company_lookup(CONFIG, NAME)
        self.assertFalse(r["ok"])
        self.assertNotIn(m.RISK, r["calls"])

