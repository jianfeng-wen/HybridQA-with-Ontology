"""Small, redacted connectivity checks; never changes experiment or .env files."""
import json
import os
import time
import uuid
from pathlib import Path
import httpx


ROOT=Path(__file__).resolve().parents[1]
BASE='https://opencode.ai/inference/go'
MODELS=('deepseek-v4.1-flash','qwen3.8-flash')


def run():
    key=os.environ['OPENCODE_GO_API_KEY']
    session=str(uuid.uuid4())
    common={'User-Agent':'FiboHybridQAConnectivity/1.0','x-opencode-session':session}
    report={'base_url':BASE,'model_checks':[],'project_env_changed':False,
        'purpose':'minimal connectivity and JSON-response check; no dataset submitted'}
    with httpx.Client(timeout=60,follow_redirects=False) as client:
        start=time.monotonic()
        try:
            response=client.get(BASE+'/v1/models',headers={**common,'Authorization':'Bearer '+key})
            info={'status':response.status_code,'seconds':round(time.monotonic()-start,2)}
            if response.is_success:
                body=response.json();rows=body.get('data',[]) if isinstance(body,dict) else body
                ids={row['id'] for row in rows if isinstance(row,dict) and 'id' in row}
                info.update(total_models=len(ids),requested_models={m:m in ids for m in MODELS})
            else:info['error']=response.text.replace(key,'[REDACTED]')[:800]
            report['model_list']=info
            print('MODELS',json.dumps(info,ensure_ascii=False),flush=True)
        except Exception as exc:
            report['model_list']={'error_type':type(exc).__name__,'error':str(exc).replace(key,'[REDACTED]')[:600]}
        for model in MODELS:
            protocol='openai' if model.startswith('deepseek') else 'anthropic'
            url=BASE+('/openai/v1/chat/completions' if protocol=='openai' else '/anthropic/v1/messages')
            system='Connectivity check. Return exactly this JSON object and nothing else: {"ok":true}'
            headers={**common,'Content-Type':'application/json'}
            if protocol=='openai':
                headers['Authorization']='Bearer '+key
                payload={'model':model,'messages':[{'role':'system','content':system},{'role':'user','content':'Return the JSON now.'}],
                    'max_tokens':256,'temperature':0,'response_format':{'type':'json_object'},'thinking':{'type':'disabled'}}
            else:
                headers.update({'x-api-key':key,'anthropic-version':'2023-06-01'})
                payload={'model':model,'system':system,'messages':[{'role':'user','content':'Return the JSON now.'}],
                    'max_tokens':256,'temperature':0,'thinking':{'type':'disabled'}}
            record={'model':model,'protocol':protocol,'endpoint':url};start=time.monotonic()
            try:
                response=client.post(url,headers=headers,json=payload)
                record.update(http_status=response.status_code,seconds=round(time.monotonic()-start,2))
                if response.is_success:
                    data=response.json()
                    if protocol=='openai':
                        choice=data['choices'][0];text=choice['message'].get('content') or '';stop=choice.get('finish_reason')
                    else:
                        text=''.join(b.get('text','') for b in data.get('content',[]) if b.get('type')=='text');stop=data.get('stop_reason')
                    try:valid=json.loads(text)=={'ok':True}
                    except (ValueError,TypeError):valid=False
                    record.update(json_ok=valid,response_text=text.replace(key,'[REDACTED]')[:200],stop_reason=stop,
                        response_model=data.get('model'),usage=data.get('usage'))
                else:record['error']=response.text.replace(key,'[REDACTED]')[:1400]
            except Exception as exc:
                record.update(error_type=type(exc).__name__,error=str(exc).replace(key,'[REDACTED]')[:800])
            report['model_checks'].append(record)
            print('CHECK',json.dumps(record,ensure_ascii=False),flush=True)
    folder=ROOT/'outputs/opencode_go_connectivity';folder.mkdir(parents=True,exist_ok=True)
    (folder/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':run()
