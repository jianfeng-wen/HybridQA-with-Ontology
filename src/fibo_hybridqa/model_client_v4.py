"""Keep old frozen backend untouched; honor the declared budget on either API."""
import json
import httpx
from urllib.parse import urlsplit
from uuid import uuid4
from .backend import ModelClient as OriginalClient


class ModelClient(OriginalClient):
    def __init__(self,env):
        super().__init__(env)
        parsed=urlsplit(self.url)
        self.is_opencode_go=parsed.hostname=='opencode.ai' and parsed.path.rstrip('/').startswith(('/inference/go','/zen/go'))
        self.go_headers={}
        if self.is_opencode_go:
            timeout=httpx.Timeout(float(env.get('LLM_REQUEST_TIMEOUT_SECONDS','300')),connect=20)
            self.go_headers={'User-Agent':env.get('LLM_USER_AGENT','FiboHybridQA/1.0'),
                'x-opencode-session':env.get('OPENCODE_SESSION_ID') or str(uuid4())}
            if self.protocol=='anthropic':
                self.client.headers.update(self.go_headers)
                self.client.timeout=timeout
            else:
                # The pipeline already owns transport retries. Avoid SDK retries
                # multiplying them for long ontology-generation requests.
                self.client=self.client.with_options(timeout=timeout,max_retries=0)

    def complete(self,system,value):
        if self.protocol!='openai':return super().complete(system,value)
        options={}
        if self.is_opencode_go:
            options['extra_headers']=self.go_headers
            if self.env.get('LLM_THINKING'):
                options['extra_body']={'thinking':{'type':self.env['LLM_THINKING']}}
        response=self.client.chat.completions.create(model=self.env['OPENAI_MODEL'],
            messages=[{'role':'system','content':system},{'role':'user','content':json.dumps(value,ensure_ascii=False)}],
            temperature=0,max_tokens=int(self.env.get('LLM_MAX_TOKENS','6000')),response_format={'type':'json_object'},**options)
        return response.choices[0].message.content or '',response.usage.model_dump() if response.usage else None,response.choices[0].finish_reason
