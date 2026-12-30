"""Deterministic transport fixtures. No real tokens, network or legal advice."""
import json
import socket
import unittest
from unittest.mock import Mock, patch

import review_ai as ai


CONFIG = {"DEEPSEEK_API_KEY": "fixture-key", "QCC_API_KEY": "other-secret",
          "DEEPSEEK_URL": "https://not-a-provider.invalid"}
DATA = {"text": "租赁合同\n第八条 【人员1】应当自行\n承担全部维修费用。",
        "role": "承租方", "focus": "维修", "note": "口头说按原因分。",
        "raw": "不得外发", "file": "不得外发", "company": "不得外发"}
REF = {"title": "中华人民共和国民法典", "article": "第712条"}
PLAN = {"query": "出租人 维修义务", "refs": [REF],
        "findings": [{"quote": "承担全部维修费用。", "point": "谁来承担？"}]}
ISSUE = {"title": "费用范围过宽", "quote": "【人员1】应当自行承担全部维修费用。",
         "severity": "中", "impact": "可能需要负担超出预期的费用。",
         "revision": "双方应按事先约定的维修范围承担费用。",
         "talk": "能否一起列出双方需要承担的事项？", "sources": [0, 1, 1, True, 12, -1]}
FINAL = {"summary": "请先核对责任范围。", "issues": [ISSUE]}
EVIDENCE = [
    dict(REF, text="未核实资料不得传给模型", verified=False),
    dict(REF, text="模拟法条供单元测试，不是真实法律内容", source="企查查",
         verified=True, url="https://example.invalid/law", status="现行有效"),
]


def wire(payload, status=200):
    response = Mock(status=status)
    response.read.return_value = json.dumps(payload, ensure_ascii=False).encode()
    return response


def chat(payload, reason="stop"):
    content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return wire({"choices": [{"finish_reason": reason, "message": {"content": content}}]})


class ReviewTests(unittest.TestCase):
    def setUp(self):
        guard = patch("review_ai.http.client.HTTPSConnection", autospec=True)
        self.http = guard.start()
        self.addCleanup(guard.stop)
        self.conn = self.http.return_value
        self.lookup = Mock(return_value={"evidence": EVIDENCE, "calls": ["企查查法条详情"],
                                         "message": "按测试材料返回。"})

    def request(self, index):
        method, route, body, headers = self.conn.request.call_args_list[index].args
        self.assertEqual((method, route), ("POST", "/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer fixture-key")
        request = json.loads(body)
        self.assertEqual(request["response_format"], {"type": "json_object"})
        self.assertEqual(request["thinking"], {"type": "disabled"})
        self.assertEqual(request["model"], "deepseek-flash")
        self.assertIn("JSON", request["messages"][0]["content"])
        user = request["messages"][1]["content"]
        for token in ("不得外发", "other-secret", "fixture-key", "未核实资料不得传给模型"):
            self.assertNotIn(token, user)
        return json.loads(user)

    def test_two_steps_and_verified_indices(self):
        self.conn.getresponse.side_effect = [chat(PLAN), chat(FINAL)]
        output = ai.review(CONFIG, DATA, self.lookup)
        self.assertEqual(self.http.call_count, 2)
        self.assertEqual(self.conn.close.call_count, 2)
        self.assertTrue(all(c.args[0] == "api.deepseek.com" for c in self.http.call_args_list))
        self.lookup.assert_called_once_with(CONFIG, "出租人 维修义务", [REF])
        self.assertEqual(self.request(0)["text"], DATA["text"])
        self.assertEqual(self.request(1)["evidence"], [
            dict(REF, index=1, text=EVIDENCE[1]["text"])])
        self.assertEqual(output["issues"][0]["sources"], [1])
        self.assertEqual(output["issues"][0]["quote"], "【人员1】应当自行\n承担全部维修费用。")
        self.assertEqual(output["calls"], ["DeepSeek 初审", "企查查法条详情", "DeepSeek 生成报告"])

    def test_dispatch_with_local_mcp_and_model_transport_fixtures(self):
        import api
        import mcp_tools as mcp
        session = "0" * 48
        settings = {k: CONFIG[k] for k in ("DEEPSEEK_API_KEY", "QCC_API_KEY")}
        data = {k: DATA[k] for k in ("text", "role", "focus", "note")}
        data["confirmed"] = True
        article = dict(REF, text="仅供本地测试的虚构条文。", url="https://legal.qcc.com/fixture",
                       article_id="fixture42", validity="现行有效", effective_date="2021-01-01")
        client = Mock()
        client.tools = {
            mcp.SEARCH: {"properties": {"keyword": {}}},
            mcp.DETAIL: {"properties": {"title": {}, "article": {}}},
        }
        client._request.side_effect = [{"structuredContent": [REF]}, {"structuredContent": article}]
        result = dict(FINAL, issues=[dict(ISSUE, sources=[0])])
        self.conn.getresponse.side_effect = [chat(PLAN), chat(result), chat({"answer": "可以先沟通维修范围。"})]
        with patch("api.os.getenv", return_value=""), patch.object(mcp._Pool, "get", return_value=client):
            api.dispatch("/api/settings", settings, session)
            try:
                review = api.dispatch("/api/review", data, session)
                self.assertEqual(review["issues"][0]["sources"], [0])
                self.assertTrue(review["evidence"][0]["verified"])
                self.assertEqual(review["calls"][1:3], [mcp.SEARCH, mcp.DETAIL])
                issue = {k: v for k, v in review["issues"][0].items() if k != "sources"}
                follow = dict(data, issues=[issue], history=[], question="怎么商量？")
                answer = api.dispatch("/api/followup", follow, session)
                self.assertEqual(answer["answer"], "可以先沟通维修范围。")
                calls = [call.args[1]["arguments"] for call in client._request.call_args_list]
                self.assertEqual(calls, [{"keyword": PLAN["query"]}, REF])
                self.assertEqual(self.http.call_count, 3)
            finally:
                api.dispatch("/api/clear", {}, session)

    def test_probe_read_only(self):
        self.conn.getresponse.return_value = wire({"data": [{"id": "deepseek-flash"}]})
        self.assertTrue(ai.probe(CONFIG)["ok"])
        self.assertEqual(self.conn.request.call_args.args[:3], ("GET", "/models", None))
        self.assertFalse(ai.probe(dict(CONFIG, DEEPSEEK_MODEL="deepseek-v4-pro"))["ok"])
        self.assertFalse(ai.probe(dict(CONFIG, DEEPSEEK_MODEL="other-url"))["ok"])
        self.assertEqual(self.http.call_count, 2)

    def test_missing_key_and_invalid_fields_before_send(self):
        for config in ({}, dict(CONFIG, DEEPSEEK_API_KEY="fixture-key\nextra"),
                       dict(CONFIG, DEEPSEEK_MODEL="https://example.invalid")):
            with self.assertRaises(ai.ReviewError):
                ai.review(config, DATA, self.lookup)
        with self.assertRaises(ai.ReviewError):
            ai.review(CONFIG, {"text": "  "}, self.lookup)
        with self.assertRaises(ai.ReviewError):
            ai.followup(CONFIG, DATA)
        self.assertFalse(ai.probe({})["ok"])
        self.http.assert_not_called()
        self.lookup.assert_not_called()

    def test_disallow_arbitrary_legal_arguments(self):
        plan = dict(PLAN, query="出租人 秘密公司 维修义务")
        self.conn.getresponse.side_effect = [chat(plan), chat(FINAL)]
        result = ai.review(CONFIG, DATA, self.lookup)
        self.lookup.assert_not_called()
        self.assertNotIn("秘密公司", repr(self.request(1)))
        self.assertEqual(result["issues"][0]["sources"], [])
        self.assertIn("待核实", result["message"])
        plan = dict(PLAN, refs=[{"title": "《民法典》", "article": "712"},
                                dict(REF, title="甲公司"), dict(REF, article="第101010条"),
                                REF, dict(REF, article="第713条"), dict(REF, article="第714条")])
        self.conn.getresponse.side_effect = [chat(plan), chat(FINAL)]
        ai.review(CONFIG, DATA, self.lookup)
        self.lookup.assert_called_once_with(CONFIG, PLAN["query"], [REF, dict(REF, article="第713条")])

    def test_partial_report_retains_only_valid_quotes_and_suggestions(self):
        report = dict(FINAL, issues=[ISSUE, dict(ISSUE, quote="合同中没有"),
                                    dict(ISSUE, impact="据民法典第555条"),
                                    dict(ISSUE, title="第100条规定")])
        self.conn.getresponse.side_effect = [chat(PLAN), chat(report)]
        result = ai.review(CONFIG, DATA, self.lookup)
        self.assertIn("隐藏", result["message"])
        self.assertEqual(len(result["issues"]), 1)
        self.assertNotIn("第555条", repr(result))
        with self.assertRaises(ai.ReviewError):
            ai._report(dict(FINAL, issues=[dict(ISSUE, quote="不存在")]), DATA["text"], {})
        self.assertFalse(ai._anchor("重复", "重复重复"))
        self.assertEqual(ai._report(dict(FINAL, issues=[]), DATA["text"], {})[1], [])

    def test_lookup_failure_still_generates_unverified_contract_review(self):
        self.lookup.side_effect = RuntimeError("other-secret")
        self.conn.getresponse.side_effect = [chat(PLAN), chat(FINAL)]
        result = ai.review(CONFIG, DATA, self.lookup)
        self.assertNotIn("other-secret", repr(result))
        self.assertIn("待核实", result["message"])
        self.assertFalse(result["evidence"])
        self.assertFalse(self.request(1)["evidence"])
        self.assertFalse(result["issues"][0]["sources"])

    def test_empty_truncated_malformed_or_denied_without_retries(self):
        for response in [chat("  "), chat(PLAN, "length"), chat("[]"), chat("{"),
                         wire({"error": "fixture-key"}, 401), wire({"error": "fixture-key"}, 302),
                         wire({"error": "fixture-key"}, 429), wire({})]:
            self.conn.reset_mock()
            self.conn.getresponse.return_value = response
            with self.assertRaises(ai.ReviewError) as err:
                ai.review(CONFIG, DATA, self.lookup)
            self.conn.request.assert_called_once()
            self.conn.close.assert_called_once()
            self.assertNotIn("fixture-key", str(err.exception))
        self.lookup.assert_not_called()
        self.conn.getresponse.side_effect = socket.timeout("fixture-key")
        failed = ai.probe(CONFIG)
        self.assertFalse(failed["ok"])
        self.assertIn("超时", failed["message"])
        self.assertNotIn("fixture-key", str(failed))

    def test_followup_only_sends_masked_dialog_fields(self):
        self.conn.getresponse.return_value = chat({"answer": "第八条可以这样商量。"})
        question = dict(DATA, question="能不能委婉一些？",
                        issues=[dict(ISSUE, hidden="不得外发")],
                        history=[dict(question=str(i), answer="好", hidden="不得外发") for i in range(6)])
        result = ai.followup(CONFIG, question)
        self.assertEqual(result["answer"], "第八条可以这样商量。")
        self.assertEqual(len(self.request(0)["history"]), 4)
        self.assertEqual(self.request(0)["history"][0]["question"], "2")
        self.assertEqual(self.request(0)["issues"][0]["title"], ISSUE["title"])
        self.conn.getresponse.return_value = chat({"answer": "民法典第999条明确规定"})
        with self.assertRaises(ai.ReviewError):
            ai.followup(CONFIG, question)


if __name__ == "__main__":
    unittest.main()
