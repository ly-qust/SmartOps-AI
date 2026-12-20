"""邮件待办。SMTP 的接受只表明渠道接手，不能证明收件人已经收到。"""
import smtplib
import socket
import ssl
from datetime import timedelta
from email.message import EmailMessage

from sqlalchemy import text

from . import egress
from .security import one, utc
from .site_worker import transaction


class MailConnection(smtplib.SMTP):
    """先验证全部解析结果，再固定地址。TLS 仍按原域名验证。"""
    def __init__(self, profile):
        self.profile = profile
        super().__init__(profile.host,profile.port,local_hostname="smartops.local",timeout=5)

    def _get_socket(self,host,port,timeout):
        ip = egress.approved(self.profile,socket.getaddrinfo(host,port,type=socket.SOCK_STREAM))
        sock = socket.create_connection((ip,port),timeout)
        try:
            if sock.getpeername()[0]!=ip:
                raise egress.Denied
            if self.profile.mode=="smtps":
                return ssl.create_default_context(cafile=self.profile.ca).wrap_socket(sock,server_hostname=host)
            return sock
        except BaseException:
            sock.close()
            raise


def send(item):
    sending = False
    try:
        cfg = egress.load().mail.get(item.route)
        if not cfg or cfg.identity()!=item.audience:
            return "failed","policy_changed"
        msg = EmailMessage()
        msg["From"],msg["To"] = cfg.sender,cfg.recipient
        label = "故障" if item.transition_name=="fired" else "恢复"
        msg["Subject"] = f"[SmartOps] {label} · {item.name} · #{item.alert_id}"
        msg.set_content(f"网站 {item.name} · {item.location}\n事件 #{item.alert_id} · {label}\n"
                        f"计划时刻 {item.at} UTC\n请在授权控制台回看检查记录。")
        smtp = MailConnection(cfg)
        try:
            if cfg.username:
                smtp.login(cfg.username,cfg.password.get_secret_value())
            sending = True
            smtp.send_message(msg)
            return "accepted",None
        finally:
            smtp.close()
    except egress.Denied:
        return "failed","policy_changed"
    except (smtplib.SMTPResponseException,smtplib.SMTPRecipientsRefused):
        return "retry","smtp_refused"
    except (OSError,ValueError):
        # DATA 后断线可能已送达，不能盲目重发。
        return ("unknown","lost_reply") if sending else ("retry","connect")


def deliver():
    with transaction() as db:
        now = utc()
        db.execute(text("""UPDATE notification_outbox SET state='unknown',reason='worker_lost'
                          WHERE state='sending' AND due_at<:now"""),dict(now=now))
        item = one(db,"""SELECT n.*,p.name,p.location,p.route current_route,p.audience current_audience,
            IF(n.transition_name='fired',a.fired_at,a.recovered_at) AS at
            FROM notification_outbox n JOIN alerts a ON a.id=n.alert_id JOIN probes p ON p.id=a.probe_id
            WHERE n.state IN ('pending','retry') AND n.due_at<=:now AND NOT EXISTS (
                SELECT 1 FROM notification_outbox prev WHERE prev.alert_id=n.alert_id
                AND prev.id<n.id AND prev.state IN ('pending','retry','sending'))
            ORDER BY n.due_at,n.id LIMIT 1 FOR UPDATE OF n SKIP LOCKED""",now=now)
        if not item:
            return
        if item.route!=item.current_route or item.audience!=item.current_audience:
            db.execute(text("""UPDATE notification_outbox SET state='failed',reason='policy_changed'
                              WHERE id=:pk"""),dict(pk=item.id))
            return "failed"
        db.execute(text("""UPDATE notification_outbox SET state='sending',attempts=attempts+1,
                   due_at=:lease WHERE id=:pk"""),dict(pk=item.id,lease=now+timedelta(minutes=2)))
    state,reason = send(item)
    if item.attempts>=2 and state=="retry":
        state = "failed"
    with transaction() as db:
        db.execute(text("""UPDATE notification_outbox SET state=:state,reason=:reason,due_at=:due
                          WHERE id=:pk AND state='sending'"""),
                   dict(state=state,reason=reason,pk=item.id,due=utc()+timedelta(seconds=5*2**item.attempts)))
    return state
