"""Minimal project-local model transport; secrets never enter persisted records."""
import json
from urllib.parse import urlsplit
import httpx
from openai import OpenAI


class ModelClient:
    def __init__(self,env):
        self.env=env
        url=(env.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        protocol=env.get("LLM_PROTOCOL","auto")
        self.protocol=("anthropic" if "/anthropic" in urlsplit(url).path else "openai") if protocol=="auto" else protocol
        if self.protocol not in {"openai","anthropic"}:raise ValueError("LLM_PROTOCOL must be auto, openai or anthropic")
        self.url=url
        self.client=httpx.Client(timeout=90) if self.protocol=="anthropic" else OpenAI(api_key=env["OPENAI_API_KEY"],base_url=url,timeout=90,max_retries=1)

    def complete(self,system,value):
        if self.protocol=="anthropic":
            endpoint=self.url+("/messages" if self.url.endswith("/v1") else "/v1/messages")
            body={"model":self.env["OPENAI_MODEL"],"system":system,"messages":[{"role":"user","content":json.dumps(value,ensure_ascii=False)}],"temperature":0,"max_tokens":int(self.env.get("LLM_MAX_TOKENS", "10000"))}
            if "deepseek" in self.env["OPENAI_MODEL"].casefold() or self.env.get("LLM_THINKING"):
                body["thinking"]={"type":self.env.get("LLM_THINKING", "disabled")}
            res=self.client.post(endpoint,headers={"x-api-key":self.env["OPENAI_API_KEY"],"anthropic-version":"2023-06-01"},json=body)
            res.raise_for_status();data=res.json()
            text="".join(x.get("text","") for x in data.get("content",[]) if x.get("type")=="text")
            return text,data.get("usage"),"stop" if data.get("stop_reason")=="end_turn" else data.get("stop_reason")
        res=self.client.chat.completions.create(model=self.env["OPENAI_MODEL"],messages=[{"role":"system","content":system},{"role":"user","content":json.dumps(value,ensure_ascii=False)}],temperature=0,max_tokens=6000,response_format={"type":"json_object"})
        return res.choices[0].message.content or "",res.usage.model_dump() if res.usage else None,res.choices[0].finish_reason

    def close(self):self.client.close()
