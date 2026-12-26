"""Persistent single-worker queue. No network calls until a specific quote is approved."""
import contextlib
import csv
import fnmatch
import json
import os
import sqlite3
import threading
import time
from decimal import Decimal
from pathlib import Path

from . import chats, files, review
from .db import connect, dump, get, now, save_evidence

MODULES=("files","chat","asr","ocr","models")
OPEN=("queued","running","paused","review")
MEDIA=("asr","ocr")

def _array(items):
    if not isinstance(items,list) or len(items)>300:raise ValueError("请缩小筛选列表")
    return [review.string(x,512) for x in items if x]

def _new(c,module,provider,config):
    return c.execute("""INSERT INTO jobs(module,provider,state,config,created,updated)
        VALUES(?,?,'queued',?,?,?)""",(module,provider,dump(config),now(),now())).lastrowid

def source_config(home,data,module):
    if data.get("authorized") is not True:raise ValueError("请确认本人有权使用所选数据")
    root=files.safe_path(review.string(data.get("path"),4096),home,directory=module=="files")
    if module=="chat" and root.suffix.lower() not in (".csv",".json",".jsonl"):
        raise ValueError("只支持本人授权的明文导出 CSV、JSON、JSONL")
    start=chats.parse_date(data.get("start"))
    end=chats.parse_date(data.get("end"))
    if start>end:raise ValueError("开始日期晚于结束日期")
    cfg=dict(path=str(root),start=start,end=end,project=review.string(data.get("project","")),chats=_array(data.get("chats",[])),
             exclude=_array(data.get("exclude",[])),all_dates=data.get("all_dates") is True,rehash=data.get("rehash") is True)
    if module=="chat":
        s=root.stat()
        cfg.update(size=s.st_size,mtime=s.st_mtime_ns,total=None,done=0,skipped=0,failed=0,position=0)
    return cfg

def enqueue(home,data):
    with connect(home) as c:
        if get(c,"demo"):raise ValueError("演示库只允许核对合成记录")
    module=data.get("module")
    provider=data.get("provider","local")
    if module not in MODULES:raise ValueError("未知任务")
    cfg={}
    if module in ("files","chat"):
        cfg=source_config(home,data,module)
    elif module=="models":
        component=data.get("component","auto")
        if data.get("download") is not True or component not in ("auto","all","asr","ocr","cuda","audio","whisper"):
            raise ValueError("模型下载须由本人同意")
        cfg["component"]=component
    elif module in MEDIA:
        if provider!="local":
            from . import providers
            if not providers.catalog().get(provider,{}).get(module):
                raise ValueError("所选服务不支持此种识别")
        profile=data.get("profile","auto")
        device=data.get("device","cpu")
        if profile not in ("auto","lite","standard","skip") or device not in ("cpu","cuda","whisper"):
            raise ValueError("不支持的媒体配置")
        cfg=dict(profile=profile,device=device,limit=review.integer(data.get("limit",100),1,100000),
                project=review.string(data.get("project","")),query=review.string(data.get("query","")),kind="file")
        if "year" in data:
            review.scope(data["year"],data.get("month"))
            cfg.update(year=data["year"],month=data.get("month"))
        if provider!="local" and "year" not in cfg:raise ValueError("云端识别需要指定年度")
        cfg["repeat"]=data.get("repeat") is True
    if module not in MEDIA and provider!="local":raise ValueError("仅语音和图片可选云端")
    with connect(home) as c:
        c.execute("BEGIN IMMEDIATE")
        ix=_new(c,module,provider,cfg)
        if module in MEDIA:
            where,args=review.filters(c,cfg) if "year" in cfg else ("e.active=1 AND e.kind='file'",[])
            if not cfg["repeat"]:where+=" AND e.transcript=''"
            # A duplicate hash needs only one recognition and one spend reservation.
            c.execute(f"""INSERT INTO tasks(job,label,ref,state)
                SELECT ?,e.source,min(e.id),'pending' FROM evidence e WHERE {where}
                AND json_extract(e.meta,'$.media')=? GROUP BY e.sha ORDER BY min(e.id) LIMIT ?""",
                [ix,*args,module,cfg["limit"]])
        elif module=="models":
            c.execute("INSERT INTO tasks(job,label,ref,state) VALUES(?,?,0,'pending')",(ix,cfg["component"]))
        return ix

def _job(c,ix):
    row=c.execute("SELECT * FROM jobs WHERE id=?",(review.integer(ix,1,2**53-1),)).fetchone()
    if not row:raise ValueError("找不到该任务")
    return dict(row)

def totals(c,job):
    cfg=json.loads(job["config"])
    stats=dict(pending=0,processing=0,done=0,skipped=0,failed=0,quoted=0,cancelled=0)
    cost=0
    seconds=0
    units=0
    estimate=Decimal(0)
    for r in c.execute("SELECT state,count(*),sum(cost),sum(seconds),sum(unit) FROM tasks WHERE job=? GROUP BY state",(job["id"],)):
        stats[r[0]]=r[1]
        if r[0] in ("quoted","processing","done","failed"):
            cost+=r[2]
            seconds+=r[3]
            units+=r[4]
    if "excluded" in stats:
        stats["skipped"]+=stats.pop("excluded")
    if job["module"]=="chat":
        stats.update({k:cfg[k] for k in ("done","failed","skipped")})
        stats["pending"]=max(0,(cfg.get("total") or 0)-job["cursor"])
        if job["state"]=="cancelled":
            stats["cancelled"],stats["pending"]=stats["pending"],0
        elif job["state"]=="running" and stats["pending"]:
            stats["processing"]=1
            stats["pending"]-=1
    if job["provider"]!="local":
        for row in c.execute("SELECT price,count(*) FROM tasks WHERE job=? AND state IN ('quoted','processing','done','failed') GROUP BY price",(job["id"],)):
            estimate+=Decimal(row[0])*row[1]
    return stats,cost,seconds,units,str(estimate)

def report(c,job):
    cfg=json.loads(job["config"])
    stats,cost,seconds,units,estimated=totals(c,job)
    quoted=c.execute("SELECT coalesce(sum(cost),0),coalesce(sum(bytes),0),coalesce(sum(seconds),0) FROM tasks WHERE job=? AND state='quoted'",(job["id"],)).fetchone()
    total=sum(stats.values())
    finished=sum(stats[k] for k in ("done","failed","skipped"))
    running=c.execute("SELECT label FROM tasks WHERE job=? AND state='processing' LIMIT 1",(job["id"],)).fetchone()
    rate=finished/job["elapsed"] if job["elapsed"]>0 and finished else None
    if job["provider"]!="local":
        completed=c.execute("SELECT count(*),sum(elapsed) FROM tasks WHERE job=? AND charged>0 AND state IN ('done','failed')",(job["id"],)).fetchone()
        rate=completed[0]/completed[1] if completed[1] else None
    if job["state"]=="review" or (job["module"]=="files" and not cfg.get("discovered")) or (job["module"]=="chat" and cfg.get("total") is None):
        rate=None
    eta=(total-finished)/rate if rate and job["state"] in ("running","queued") else None
    current=running[0] if running else (Path(cfg.get("path","")).name if job["state"]=="running" else "")
    if job["module"]=="chat" and cfg.get("total") is not None:total=cfg["total"]
    return {k:v for k,v in job.items() if k!="config"} | dict(stats=stats,total=total,finished=finished,rate=rate,
        eta=eta,current=current,remaining_cost=quoted[0],upload_bytes=quoted[1],audio_seconds=quoted[2],cost=cost,seconds=seconds,units=units,estimated=estimated,
        scope={k:cfg[k] for k in ("year","month","project","query","profile","device","path","start","end") if k in cfg})

def reports(c,offset=0):
    rows=[report(c,dict(r)) for r in c.execute("SELECT * FROM jobs ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'review' THEN 1 WHEN 'paused' THEN 2 WHEN 'queued' THEN 3 ELSE 4 END,CASE WHEN state='queued' THEN id ELSE -id END LIMIT 40 OFFSET ?",(review.integer(offset,0,10000000),))]
    providers=[dict(r) for r in c.execute("SELECT provider,sum(reserved) AS reserved FROM jobs WHERE provider!='local' GROUP BY provider")]
    counts={r[0]:r[1] for r in c.execute("SELECT state,count(*) FROM jobs GROUP BY state")}
    for provider in providers:
        costs=c.execute("""SELECT t.price,count(*) FROM tasks t JOIN jobs j ON j.id=t.job
              WHERE j.provider=? AND t.charged>0 GROUP BY t.price""",(provider["provider"],))
        provider["estimate"]=str(sum(Decimal(r[0])*r[1] for r in costs))
    groups=[dict(r) for r in c.execute("""SELECT module,provider,count(*) AS jobs,
        sum(state='running') AS running,sum(state='queued') AS waiting,sum(state='paused') AS paused,
        sum(state='review') AS review FROM jobs WHERE state IN ('queued','running','paused','review')
        GROUP BY module,provider ORDER BY running DESC,waiting DESC""")]
    return dict(jobs=rows,spending=providers,counts=counts,groups=groups,count=c.execute("SELECT count(*) FROM jobs").fetchone()[0])

def items(c,ix,offset=0,state=""):
    job=_job(c,ix)
    where="job=?"
    args=[ix]
    if state:
        where+=" AND state=?"
        args.append(review.string(state))
    count=c.execute("SELECT count(*) FROM tasks WHERE "+where,args).fetchone()[0]
    result=[dict(r) for r in c.execute("SELECT * FROM tasks WHERE "+where+" ORDER BY id LIMIT 50 OFFSET ?",[*args,review.integer(offset,0,10000000)])]
    return dict(results=result,total=count,job=report(c,job))

def action(home,ix,command,**data):
    with connect(home) as c:
        c.execute("BEGIN IMMEDIATE")
        j=_job(c,ix)
        state=j["state"]
        cfg=json.loads(j["config"])
        cloud=j["provider"]!="local"
        note=j["note"]
        if command=="pause" and state in ("running","queued"):
            state="paused"
        elif command=="cancel" and state in OPEN:
            state="cancelled"
            note="已停止排队，正在进行的单项可能仍会完成"
            c.execute("UPDATE tasks SET state='cancelled' WHERE job=? AND state IN ('pending','quoted')",(ix,))
        elif command=="resume" and state=="paused":
            state="queued"
        elif command=="retry" and state in ("done","failed","cancelled"):
            if j["module"]=="chat":
                cfg.update(total=None,done=0,failed=0,skipped=0,position=0)
                c.execute("DELETE FROM tasks WHERE job=?",(ix,))
                c.execute("UPDATE jobs SET cursor=0,elapsed=0 WHERE id=?",(ix,))
            elif cloud:
                # Preserve the failed job's conservative ledger. New requests need new consent.
                cfg.pop("approved",None)
                new_id=_new(c,j["module"],j["provider"],cfg)
                n=c.execute("""INSERT INTO tasks(job,label,ref,state) SELECT ?,label,ref,'pending' FROM tasks
                               WHERE job=? AND state IN ('failed','cancelled','skipped')""",(new_id,ix)).rowcount
                if not n:raise ValueError("没有可重试的项目")
                return new_id
            else:
                c.execute("UPDATE tasks SET state='pending',message='' WHERE job=? AND state IN ('failed','skipped','cancelled')",(ix,))
            note=""
            state="queued"
        elif command=="exclude" and state=="review" and cloud:
            task=review.integer(data.get("task"),1,2**53-1)
            if not c.execute("""UPDATE tasks SET state='excluded',message='本人排除，不上传'
                WHERE id=? AND job=? AND state='quoted'""",(task,ix)).rowcount:
                raise ValueError("该项已更改或不在本次清单内")
            if not c.execute("SELECT 1 FROM tasks WHERE job=? AND state='quoted'",(ix,)).fetchone():
                state="done"
                note="没有待上传项目"
        elif command=="approve" and state=="review" and cloud:
            from . import vault
            if not vault.exists(home,j["provider"]):raise ValueError("请先在本机保存该服务商的凭据")
            stats,cost,*_=totals(c,j)
            cap=review.integer(data.get("cap"),1,10000000)
            if data.get("consent") is not True or data.get("provider")!=j["provider"] or data.get("cost")!=cost or data.get("count")!=stats["quoted"]:
                raise ValueError("请重新查看并确认上传范围及费用")
            remaining=c.execute("SELECT coalesce(sum(cost),0) FROM tasks WHERE job=? AND state='quoted'",(ix,)).fetchone()[0]
            if cap<remaining+j["reserved"]:raise ValueError("费用上限低于保守预留总额，请减少数量或调整上限")
            cfg["approved"]=True
            c.execute("UPDATE jobs SET cap=?,elapsed=0 WHERE id=?",(cap,ix))
            state="queued"
            note="已授权，仅按清单逐项处理"
        else:raise ValueError("任务状态已变化，请刷新")
        c.execute("UPDATE jobs SET state=?,note=?,config=?,updated=? WHERE id=?",(state,note,dump(cfg),now(),ix))
        return ix

def recover(c):
    """Called only by the worker holding the directory lock."""
    c.execute("BEGIN IMMEDIATE")
    c.execute("""UPDATE tasks SET state='failed',message='上次上传中断，计费未知；请核对账单后手动重试'
                 WHERE state='processing' AND charged>0""")
    c.execute("UPDATE tasks SET state='pending' WHERE state='processing'")
    for r in c.execute("SELECT * FROM jobs WHERE state IN ('running','queued','paused')"):
        cfg=json.loads(r["config"])
        if r["provider"]!="local" and cfg.pop("approved",False):
            c.execute("UPDATE jobs SET state='paused',config=?,note='程序重启，请继续以复核剩余上传' WHERE id=?",(dump(cfg),r["id"]))
        elif r["state"]=="running":
            c.execute("UPDATE jobs SET state='paused',note='上次运行中断，点击继续恢复' WHERE id=?",(r["id"],))
    c.commit()

@contextlib.contextmanager
def worker_lock(home):
    Path(home).mkdir(mode=0o700,parents=True,exist_ok=True)
    with (Path(home)/"worker.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name=="nt":
                import msvcrt
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            raise ValueError("本资料库已有运行实例，请在已打开的本地网页管理任务") from None
        yield

def _note(c,ix,text):
    c.execute("UPDATE jobs SET note=?,updated=? WHERE id=?",(text,now(),ix))
    c.commit()

def _active(c,ix,stop):
    return not stop.is_set() and _job(c,ix)["state"]=="running"

def _discover(c,home,j,cfg,stop):
    root=files.safe_path(cfg["path"],home,directory=True)
    ix=j["id"]
    _note(c,ix,"正在清点授权目录，尚未确定总量")
    def insert(path,state="pending",message=""):
        c.execute("INSERT OR IGNORE INTO tasks(job,label,ref,state,message) VALUES(?,?,0,?,?)",(ix,str(path),state,message))
    def denied(exc):
        insert(exc.filename or root,"failed","目录无法访问")
    for parent,dirs,names in os.walk(root,onerror=denied,followlinks=False):
        folder=Path(parent)
        def excluded(path):
            return any(fnmatch.fnmatchcase(path.relative_to(root).as_posix().casefold(),p.replace("\\","/").casefold())
                       or fnmatch.fnmatchcase(path.name.casefold(),p.casefold()) for p in cfg["exclude"])
        for name in dirs.copy():
            path=folder/name
            try:
                if name.startswith(".") or excluded(path):raise ValueError()
                files.safe_path(path,home,directory=True)
            except (OSError,ValueError):
                dirs.remove(name)
                insert(path,"skipped","目录被排除、不可访问或为链接")
        for k,name in enumerate(names):
            path=folder/name
            if k%200==0:
                c.commit()
                if not _active(c,ix,stop):return False
            if name.startswith((".","~$")) or excluded(path):continue
            if path.suffix.lower() in files.SUPPORTED:insert(path)
        c.commit()
        if not _active(c,ix,stop):return False
    cfg["discovered"]=True
    c.execute("UPDATE jobs SET config=? WHERE id=?",(dump(cfg),ix))
    _note(c,ix,"逐文件提取正文与元数据")
    return True

def _chat(c,home,j,cfg,stop):
    path=files.safe_path(cfg["path"],home)
    ix=j["id"]
    def verify():
        s=path.stat()
        if s.st_size!=cfg["size"] or s.st_mtime_ns!=cfg["mtime"]:
            raise ValueError("导出文件已变化，请重新导入。之前已提交的记录保留")
    verify()
    if cfg["total"] is None:
        _note(c,ix,"清点导出消息，尚未确定总量")
        count=0
        for count,_ in enumerate(chats.record_stream(path),1):
            if count%500==0 and not _active(c,ix,stop):return
        cfg["total"]=count
        c.execute("UPDATE jobs SET config=? WHERE id=?",(dump(cfg),ix))
    _note(c,ix,"批量导入 · 按时间与会话筛选")
    t=time.perf_counter()
    pos=j["cursor"]
    def checkpoint():
        nonlocal t
        verify()
        c.execute("UPDATE jobs SET cursor=?,config=?,elapsed=elapsed+?,updated=? WHERE id=?",
                  (pos,dump(cfg),time.perf_counter()-t,now(),ix))
        t=time.perf_counter()
        c.commit()
    for index,(n,row,meta) in enumerate(chats.record_stream(path),1):
        if index<=j["cursor"]:
            if index%1000==0 and not _active(c,ix,stop):return
            continue
        try:
            record=chats.adapt(path,n,row,meta,cfg)
            if record and save_evidence(c,record)[1]:
                cfg["done"]+=1
            else:cfg["skipped"]+=1
        except (TypeError,ValueError,OverflowError,OSError,RecursionError):
            cfg["failed"]+=1
            c.execute("INSERT INTO tasks(job,label,ref,state,message) VALUES(?,?,?,'failed',?)",
                      (ix,f"记录 {n}",n,"消息或时间格式错误、会话缺失，未导入"))
        pos=index
        if pos%200==0:
            checkpoint()
            if not _active(c,ix,stop):return
    checkpoint()
    if not cfg["total"]:_note(c,ix,"导出中没有消息，请核对格式和范围")
    elif cfg["failed"]:_note(c,ix,"部分记录未能读取，请查看失败清单")
    else:_note(c,ix,"导入结束 · 跳过数含重复及范围外记录")

def _media(c,home,j,cfg,task):
    kind=j["module"]
    provider=j["provider"]
    path=files.safe_path(task["label"],home)
    models=Path(home)/"models"
    row=c.execute("SELECT * FROM evidence WHERE id=? AND active=1",(task["ref"],)).fetchone()
    if not row or row["source"]!=str(path) or files.media_kind(path)!=kind:
        raise ValueError("来源已变更，需重新建索引")
    if path.stat().st_size>files.MAX_FILE or files.digest(path)!=row["sha"]:
        raise ValueError("文件内容已变更，需重新建索引")
    if provider=="local":
        from . import media
        opts=dict(profile=cfg["profile"],device=cfg["device"])
        fp="local:"+kind+":"+media.fingerprint(kind,models,**opts)
    else:
        from . import providers, vault
        fp="cloud:1:"+provider+":"+kind
    cached=c.execute("SELECT result FROM cache WHERE sha=? AND fingerprint=?",(row["sha"],fp)).fetchone()
    if cached:
        result=json.loads(cached[0])
    elif provider=="local":
        result=media.recognize(path,kind,models,expected_sha256=row["sha"],**opts)
        if files.digest(path)!=row["sha"]:raise ValueError("识别时原件已变更，未保存")
    else:
        quote=providers.quote(path,kind,provider,model_dir=models)
        if quote["status"]!="ok":
            return ("skipped" if quote["status"]=="skipped" else "failed"),quote.get("reason","无法报价")
        if quote["sha256"]!=row["sha"]:raise ValueError("报价时文件发生变化")
        amount=review.integer(quote["price_fen"],1,10000000)
        price=str(Decimal(quote["price_yuan"]))
        if not cfg.get("approved"):
            c.execute("UPDATE tasks SET cost=?,price=?,seconds=?,unit=?,bytes=? WHERE id=?",
                     (amount,price,quote["seconds"],quote["units"],quote.get("upload_bytes",0),task["id"]))
            return "quoted",quote["description"]
        if task["cost"]!=amount or task["price"]!=price or quote["units"]!=task["unit"]:
            raise ValueError("报价变化，未上传，请重新预估")
        credentials=vault.load(home,provider)
        # Persist the maximum cost BEFORE making any request. Never release a reservation on timeout.
        c.execute("BEGIN IMMEDIATE")
        updated=c.execute("""UPDATE jobs SET reserved=reserved+? WHERE id=? AND state='running'
                       AND cap>=reserved+?""",(amount,j["id"],amount)).rowcount
        if not updated:
            c.rollback()
            return ("cancelled" if _job(c,j["id"])["state"]=="cancelled" else "quoted"),"上传已暂停或超出预算"
        c.execute("UPDATE tasks SET charged=? WHERE id=?",(amount,task["id"]))
        c.commit()
        result=providers.recognize(path,kind,provider,credentials,expected_sha256=row["sha"],model_dir=models)
    if result["status"]!="ok" or not result.get("text","").strip():
        return ("skipped" if result["status"]=="skipped" else "failed"),result.get("reason") or "没有识别出文字"
    text=result["text"][:files.LIMIT]
    note="仅部分识别" if result.get("partial") or len(result["text"])>len(text) else ""
    if not cached:
        c.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)",(row["sha"],fp,dump(result|{"text":text,"partial":bool(note)})))
    # A prior grant did not include newly generated text.
    c.execute("""UPDATE grants SET version='' WHERE kind='evidence' AND item IN
              (SELECT id FROM evidence WHERE sha=? AND kind='file')""",(row["sha"],))
    c.execute("""UPDATE evidence SET transcript=?,engine=?,media_note=? WHERE sha=? AND kind='file' AND active=1""",
              (text,result["engine"],note,row["sha"]))
    return "done",("使用已有识别缓存" if cached else note)

def _process(c,home,j,cfg,task):
    if j["module"]=="files":
        path=files.safe_path(task["label"],home)
        if not path.is_relative_to(Path(cfg["path"])):raise ValueError("超出工作目录")
        record,msg=files.file_row(c,path,cfg)
        if not record:return "skipped",msg
        inserted=save_evidence(c,record)[1]
        return ("done" if inserted else "skipped"),msg or ("" if inserted else "内容与时间未变化")
    if j["module"]=="models":
        from . import media
        result=media.install(Path(home)/"models",cfg["component"])
        if result.get("status") in ("error","skipped") or result.get("ok") is False:
            return "failed",str(result.get("reason","下载失败，请检查网络或磁盘空间"))
        return "done","模型已检查，详见识别设置"
    return _media(c,home,j,cfg,task)

def _error(e):
    if isinstance(e,(json.JSONDecodeError,UnicodeError,csv.Error)):return "格式错误，请检查 UTF-8 编码和导出结构"
    if isinstance(e,PermissionError):return "访问被拒绝，请检查文件权限或占用情况"
    if isinstance(e,FileNotFoundError):return "原件不存在，请检查文件位置"
    if isinstance(e,ValueError):return str(e)[:220]
    return "处理失败（"+type(e).__name__+"），请检查输入格式和本地组件"

def run_one(home,stop=None,ix=None):
    stop=stop or threading.Event()
    with connect(home) as c:
        c.execute("BEGIN IMMEDIATE")
        if ix is None:
            row=c.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
            if not row:return False
            ix=row[0]
        j=_job(c,ix)
        if j["state"]!="queued":return False
        cfg=json.loads(j["config"])
        c.execute("UPDATE jobs SET state='running',updated=? WHERE id=?",(now(),ix))
        c.commit()
        try:
            if j["module"]=="chat":
                _chat(c,home,j,cfg,stop)
            else:
                if j["module"]=="files" and not cfg.get("discovered"):
                    if not _discover(c,home,j,cfg,stop):return True
                cloud=j["provider"]!="local"
                waiting="quoted" if cloud and cfg.get("approved") else "pending"
                if cloud:_note(c,ix,"按已确认清单上传" if waiting=="quoted" else "本地核算价格与可处理性，尚未上传")
                while not stop.is_set():
                    c.execute("BEGIN IMMEDIATE")
                    if not _active(c,ix,stop):
                        c.rollback()
                        break
                    task=c.execute("SELECT * FROM tasks WHERE job=? AND state=? ORDER BY id LIMIT 1",(ix,waiting)).fetchone()
                    if not task:
                        c.commit()
                        break
                    c.execute("UPDATE tasks SET state='processing' WHERE id=?",(task["id"],))
                    c.commit()
                    started=time.perf_counter()
                    try:
                        status,msg=_process(c,home,j,cfg,task)
                    except Exception as e:
                        c.rollback()
                        status,msg="failed",_error(e)
                        if cloud and not isinstance(e,(FileNotFoundError,PermissionError)):
                            msg="服务不可用、输入变化或校验失败，请核对凭据及账单后重试"
                    elapsed=time.perf_counter()-started
                    c.execute("UPDATE tasks SET state=?,message=?,elapsed=? WHERE id=?",(status,msg[:300],elapsed,task["id"]))
                    c.execute("UPDATE jobs SET elapsed=elapsed+?,updated=? WHERE id=?",(elapsed,now(),ix))
                    c.commit()
                    if waiting=="quoted" and status=="quoted":break
                if cloud and c.execute("SELECT 1 FROM tasks WHERE job=? AND state='quoted'",(ix,)).fetchone() and _active(c,ix,stop):
                    cfg.pop("approved",None)
                    c.execute("UPDATE jobs SET state='review',config=?,note='等待本人确认上传范围和费用' WHERE id=? AND state='running'",(dump(cfg),ix))
                    return True
            if stop.is_set():
                c.execute("UPDATE jobs SET state='paused' WHERE id=? AND state='running'",(ix,))
            else:
                c.execute("""UPDATE jobs SET state='done',updated=?,note=CASE WHEN module='chat' THEN note
                    WHEN NOT EXISTS(SELECT 1 FROM tasks WHERE job=?) THEN '无匹配项目，检查范围或识别缓存'
                    WHEN EXISTS(SELECT 1 FROM tasks WHERE job=? AND state='failed') THEN '有失败项目，请查看清单'
                    ELSE '处理结束，详情见清单' END WHERE id=? AND state='running'""",(now(),ix,ix,ix))
        except Exception as e:
            c.rollback()
            c.execute("UPDATE jobs SET state='failed',updated=?,note=? WHERE id=? AND state='running'",(now(),_error(e),ix))
        return True

class Worker:
    def __init__(self,home):
        self.home=home
        self.stop=threading.Event()
        self.wake=threading.Event()
        self.thread=threading.Thread(target=self.loop,daemon=True,name="yeartrace-worker")
    def loop(self):
        while not self.stop.is_set():
            try:
                if run_one(self.home,self.stop):continue
            except sqlite3.Error:
                pass
            self.wake.wait(2)
            self.wake.clear()
    def start(self):
        with connect(self.home) as c:recover(c)
        self.thread.start()
    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join(timeout=4)
