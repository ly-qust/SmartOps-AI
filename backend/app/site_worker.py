"""独立运行 python -m app.site_worker。领取与完成分事务，网络等待不占连接。"""
import argparse
import asyncio
import json
import logging
from contextlib import contextmanager
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import egress
from .database import SCHEMA_HEAD, app_engine, verify_instance
from .security import one, utc

log = logging.getLogger(__name__)


@contextmanager
def transaction():
    with app_engine().begin() as db:
        verify_instance(db)
        if db.scalar(text("SELECT version_num FROM alembic_version")) != SCHEMA_HEAD:
            raise RuntimeError("site worker requires matching schema")
        yield db


def transition(db, site, slot, decision, step, rule):
    """调用方持有计划行锁。连续段仅按原始判定推进，人工处理字段独立。"""
    same = site.state==decision and decision in ("ok","fail")
    streak = (site.streak+1 if same else 1) if decision in ("ok","fail") else 0
    since = site.since_at if same else slot if streak else None
    active = site.active_id
    action = None
    if not active and decision=="fail" and streak>=rule["failures"]:
        active = db.execute(text("""INSERT INTO alerts(probe_id,rule_version,level,first_at,fired_at)
            VALUES (:pk,:v,:level,:since,:slot)"""),
            dict(pk=site.id,v=site.version,level=rule["level"],since=since,slot=slot)).lastrowid
        action = "fired"
    elif active and decision=="ok" and streak>=rule["successes"]:
        db.execute(text("UPDATE alerts SET good_at=:since,recovered_at=:slot WHERE id=:pk"),
                   dict(pk=active,since=since,slot=slot))
        action = "recovered"
    if action:
        db.execute(text("""INSERT INTO alert_events(alert_id,action,occurred_at)
                        VALUES (:pk,:action,:slot)"""),dict(pk=active,action=action,slot=slot))
        if site.route:
            db.execute(text("""INSERT INTO notification_outbox
                (alert_id,transition_name,route,audience,due_at) VALUES (:pk,:action,:route,:scope,:ts)"""),
                dict(pk=active,action=action,route=site.route,scope=site.audience,ts=utc()))
        if action=="recovered":
            active = None
    db.execute(text("""UPDATE probes SET state=:state,streak=:n,since_at=:since,active_id=:active,
        last_at=:last,next_at=:due WHERE id=:pk"""),
        dict(state=decision,n=streak,since=since,active=active,last=slot,due=slot+step,pk=site.id))


def claim(pk):
    with transaction() as db:
        site = one(db,"SELECT * FROM probes WHERE id=:pk AND enabled=1 FOR UPDATE",pk=pk)
        now = utc()
        if not site or site.next_at>now:
            return
        rule = json.loads(site.rule_json)
        step = timedelta(seconds=rule["interval_s"])
        slot = site.next_at
        end = slot+timedelta(seconds=rule["timeout_s"]*(1+rule["retries"])+2)
        row = one(db,"""SELECT id FROM site_checks WHERE probe_id=:pk AND location=:loc
                  AND scheduled_at=:slot FOR UPDATE""",pk=pk,loc=site.location,slot=slot)
        if row and now<=end:
            return
        # 停机数天时压缩为一个缺口，避免逐秒重放、重复外连。
        gaps = 1 if row or now<=end else 1+(now-end-timedelta(microseconds=1))//step
        if not row:
            check = db.execute(text("""INSERT INTO site_checks
                (probe_id,location,scheduled_at,deadline,decision,gap_count,rule_version,period_s)
                VALUES (:pk,:loc,:slot,:end,'pending',:n,:v,:period)"""),
                dict(pk=pk,loc=site.location,slot=slot,end=end,n=gaps,v=site.version,period=rule['interval_s'])).lastrowid
        else:
            check = row.id
        if now>end:
            db.execute(text("UPDATE site_checks SET decision='unknown',reason='missing' WHERE id=:pk"),
                       dict(pk=check))
            transition(db,site,slot+(gaps-1)*step,"unknown",step,rule)
            return
        return dict(id=check,site=pk,endpoint=site.endpoint,policy=site.policy,rule=rule)


def complete(job, attempts):
    with transaction() as db:
        site = one(db,"SELECT * FROM probes WHERE id=:pk FOR UPDATE",pk=job["site"])
        row = one(db,"SELECT * FROM site_checks WHERE id=:pk AND probe_id=:site FOR UPDATE",
                  pk=job["id"],site=site.id)
        if not row or row.received_at or row.late:
            return
        now = utc()
        rule = json.loads(site.rule_json)
        step = timedelta(seconds=rule["interval_s"])
        final = attempts[-1]
        reason = final["reason"]
        outcome = "ok" if reason=="ok" else "unknown" if reason=="policy" else "fail"
        late = None
        if now>row.deadline:
            outcome, reason = "unknown","missing"
            late = "history" if now<=row.deadline+timedelta(seconds=row.period_s) else "rejected"
        if row.decision=="pending":
            if site.next_at!=row.scheduled_at:
                raise RuntimeError("unexpected probe cursor")
            transition(db,site,row.scheduled_at,outcome,step,rule)
        elif row.reason!="missing" or not late:
            return
        keep = late!="rejected"
        db.execute(text("""UPDATE site_checks SET decision=:outcome,reason=:reason,received_at=:ts,
                attempts=:attempts,final_request_id=:rid,late=:late WHERE id=:pk"""),
                dict(outcome=outcome,reason=reason,ts=now,late=late,pk=row.id,
                     attempts=json.dumps(attempts) if keep else None,rid=final["request_id"] if keep else None))


def due():
    with transaction() as db:
        return db.execute(text("""SELECT id FROM probes WHERE enabled=1 AND next_at<=:ts
            ORDER BY next_at,id LIMIT 100"""),dict(ts=utc())).scalars().all()


async def check(pk):
    job = await asyncio.to_thread(claim,pk)
    if job:
        attempts = await egress.probe(job)
        await asyncio.to_thread(complete,job,attempts)


async def run(once=False):
    from .site_mail import deliver
    running = {}
    try:
        while True:
            for key in list(running):
                if running[key].done():
                    try:
                        running.pop(key).result()
                    except Exception as exc:
                        log.error("worker failed: %s",type(exc).__name__)
            if "mail" not in running:
                running["mail"] = asyncio.create_task(asyncio.to_thread(deliver))
            try:
                for pk in await asyncio.to_thread(due):
                    if pk not in running and len(running)<9:
                        running[pk] = asyncio.create_task(check(pk))
            except (OSError,SQLAlchemyError):
                if once:
                    raise
                log.warning("storage unavailable")
                await asyncio.sleep(3)
            if once:
                await asyncio.gather(*running.values())
                await asyncio.to_thread(deliver)
                return
            await asyncio.sleep(.5)
    finally:
        await asyncio.gather(*running.values(),return_exceptions=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once",action="store_true")
    try:
        asyncio.run(run(parser.parse_args().once))
    except KeyboardInterrupt:
        pass
