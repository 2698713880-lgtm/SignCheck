"""Strict local request boundaries. Session settings contain no contract text."""
import os
import time
import re
from threading import Lock

_FIELDS = ("DEEPSEEK_API_KEY", "QCC_API_KEY", "PKULAW_TOKEN", "DEEPSEEK_MODEL")
_SESSIONS = {}
_LOCK = Lock()
_ACTIVE = set()
_TTL = 8 * 3600
# A second check for common residual identifiers. This cannot detect every name or address.
_RESIDUAL = re.compile(r"(?<!\d)(?:\+?86[ -]?)?1[3-9](?:[ -]?\d){9}(?!\d)|"
                       r"(?<!\d)\d{6}[12]\d{10}[0-9Xx](?!\d)|"
                       r"(?<!\d)\d(?:[ -]?\d){15,21}(?!\d)|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
class Rejection(Exception):
    def __init__(self, message, status=400):
        self.status=status
        super().__init__(message)

def allowed(obj, names):
    if not isinstance(obj,dict) or set(obj).difference(names):
        raise Rejection("包含未允许的字段，未发送。")

def field(obj, key, maximum, required=False):
    value=obj.get(key,'')
    if (not isinstance(value,str) or len(value)>maximum or (required and not value.strip())
            or '\x00' in value or re.search('[\ud800-\udfff]',value)):
        raise Rejection("请检查内容长度与必填项。")
    return value

def _settings(token, action, incoming):
    now=time.monotonic()
    with _LOCK:
        for key,(last,_) in list(_SESSIONS.items()):
            if now-last > _TTL:
                del _SESSIONS[key]
        if action=='clear':
            _SESSIONS.pop(token,None)
        local=dict(_SESSIONS.get(token,(0,{}))[1])
        if action=='settings':
            allowed(incoming,_FIELDS)
            for label in incoming:
                val=field(incoming,label,4096).strip()
                if not val:
                    local.pop(label,None)
                    continue
                if label=='DEEPSEEK_MODEL':
                    if not re.fullmatch(r'deepseek-[a-zA-Z0-9._-]{1,60}',val):
                        raise Rejection("DeepSeek 模型名称请填写 deepseek-flash 等模型 ID。")
                else:
                    name={'DEEPSEEK_API_KEY':'DeepSeek API Key',
                          'QCC_API_KEY':'企查查 API Key','PKULAW_TOKEN':'北大法宝 Token'}[label]
                    val=re.sub(r'^(?:Authorization\s*[:：]\s*)?Bearer\s+', '', val, flags=re.I).strip()
                    if '://' in val or val.startswith('{'):
                        raise Rejection(name+" 一栏包含网址或配置。请只复制该平台的凭证，或在新版接口设置中单独检查。")
                    if not re.fullmatch(r'[!-~]{6,4096}',val) or re.search(r'[*<>{}"\\]|\.{3}',val) or val.lower()=="bearer":
                        raise Rejection(name+" 格式不正确。请复制完整凭证，不要填掩码或说明文字。")
                local[label]=val
        if local:
            if len(_SESSIONS)>=64 and token not in _SESSIONS:
                raise Rejection("会话过多，请重启工作台。")
            _SESSIONS[token]=(now,local)
        else:
            _SESSIONS.pop(token,None)
        return {k:local.get(k) or os.getenv(k,'') for k in _FIELDS}

def _checked(data, follow):
    base=['text','role','focus','note','confirmed']
    allowed(data,base+(['history','question','issues'] if follow else []))
    result={k:field(data,k,m,k in ('text','role')) for k,m in
            [('text',50000),('role',50),('focus',600),('note',1600)]}
    if follow:
        result['question']=field(data,'question',1200,True)
        for key in ('history','issues'):
            parts=data.get(key,[])
            if not isinstance(parts,list) or len(parts)>20:
                raise Rejection('请缩短对话或重新审查。')
            keys=('question','answer') if key=='history' else ('title','quote','impact','revision','talk','severity')
            result[key]=[]
            for part in parts:
                allowed(part,keys)
                result[key].append({k:field(part,k,6000) for k in keys})
    from unicodedata import normalize
    import json
    if _RESIDUAL.search(normalize('NFKC', json.dumps(result,ensure_ascii=False))):
        raise Rejection("仍检测到疑似电话、长号码或邮箱，请补遮后再确认。")
    return result

def dispatch(path, data, token):
    if not re.fullmatch('[0-9a-f]{48}',token):
        raise Rejection("请重新打开本机工作台。",403)
    if path not in ('/api/status','/api/probe','/api/settings','/api/clear','/api/review','/api/company','/api/followup'):
        raise Rejection("未知请求。",404)
    action=path[5:]
    if action in ('status','clear'):
        allowed(data,[])
    config=_settings(token,action,data)
    if action in ('status','settings','clear'):
        return {'configured':{k:bool(config[k]) for k in _FIELDS[:3]},
                'model':config['DEEPSEEK_MODEL'] or 'deepseek-flash'}
    if not isinstance(data,dict) or data.get('confirmed') is not True:
        raise Rejection('请先核对并确认发送范围。',403)
    with _LOCK:
        if token in _ACTIVE:
            raise Rejection("已有请求在处理，请稍后再试，避免重复扣费。",409)
        _ACTIVE.add(token)
    try:
        if action=='probe':
            allowed(data,('provider','confirmed'))
            provider=field(data,'provider',20,True)
            if provider not in ('deepseek','qcc','pkulaw'):
                raise Rejection('请选择要检查的服务。')
            if provider=='deepseek':
                from review_ai import probe
                return probe(config)
            from mcp_tools import probe
            return probe(config,provider)
        if action=='company':
            allowed(data,('name','authorized','confirmed'))
            name=field(data,'name',100,True).strip()
            if data.get('authorized') is not True:
                raise Rejection('本次尚未获得企业核查授权。',403)
            if not re.fullmatch(r'[\u3400-\u9fffA-Za-z0-9（）()·&-]{2,90}(公司|合伙企业|事务所|经营部|商行|中心|工作室|合作社|厂|店)',name):
                raise Rejection('仅可提交一家企业的完整登记名称。')
            if not config['QCC_API_KEY']:
                raise Rejection('请先在接口设置里填写企查查凭证。',409)
            from mcp_tools import company_lookup
            return company_lookup(config,name)
        checked=_checked(data,action=='followup')
        if not config['DEEPSEEK_API_KEY']:
            raise Rejection("尚未填写 DeepSeek API Key，未发送审查内容。",409)
        from review_ai import review, followup, ReviewError
        from mcp_tools import law_lookup
        try:
            if action=='followup':
                return followup(config,checked)
            return review(config,checked,law_lookup)
        except ReviewError as e:
            raise Rejection(str(e),502) from None
    finally:
        with _LOCK:
            _ACTIVE.discard(token)

