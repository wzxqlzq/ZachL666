"""One notification per live signal. SMTP I/O never holds a ledger transaction."""

from contextlib import contextmanager
from email.message import EmailMessage
from email.utils import format_datetime
import hashlib
import json
from pathlib import Path
import re
import smtplib
import ssl

from .ledger import UNIT, now, require

CONFIG = Path("/var/lib/cn-live/ledger/alerts.json")


def settings(path=CONFIG):
    if not path.exists():
        return None
    require(
        not path.is_symlink() and path.stat().st_mode & 0o077 == 0, "提醒配置权限不正确"
    )
    data = json.loads(path.read_bytes())
    require(
        data["port"] in (465, 587) and data["password"] and data["username"],
        "发信配置不完整",
    )
    for field in ("sender", "recipient"):
        require(
            re.fullmatch(r"[a-zA-Z0-9+_.-]+@[a-zA-Z0-9.-]+", data[field]),
            "邮箱格式错误",
        )
    return data


@contextmanager
def connect(config):
    ctx = ssl.create_default_context()
    host, port = config["host"], config["port"]
    if port == 465:
        client = smtplib.SMTP_SSL(host, port, timeout=12, context=ctx)
    else:
        client = smtplib.SMTP(host, port, timeout=12)
    try:
        if port == 587:
            client.starttls(context=ctx)
        client.login(config["username"], config["password"])
        yield client
    finally:
        client.close()


def message(config, row, moment):
    email = EmailMessage()
    side = "买入" if row["side"] == "BUY" else "卖出"
    code = row["symbol"].split(".")[0]
    price, qty = row["planned_price"], row["planned_qty"]
    title = f"{row['name']}（{code}）"
    email["Subject"] = f"[周选八只] {row['day']} {title} · {side}信号"
    email["Date"] = format_datetime(moment)
    email["From"] = config["sender"]
    email["To"] = config["recipient"]
    uid = hashlib.sha256(("cn-live:" + row["signal"]).encode()).hexdigest()
    email["Message-ID"] = f"<{uid}@{config['sender'].split('@')[1]}>"
    body = [
        f"{title} · {side} · {row['reason']}",
        f"信号日 {row['signal'].split(':')[0]}　预计交易日 {row['day']}",
        f"参考限价 {price / UNIT:,.2f} 元",
        f"实盘建议{side} {qty:,} 股" if qty else f"暂不建议{side}（0 股）",
        row["explanation"],
    ]
    if qty:
        body.append(f"限价金额 {price * qty / UNIT:,.2f} 元")
        if row["side"] == "BUY":
            body.append(f"预计占用 {row['reserved'] / UNIT:,.2f} 元，含预估费用和滑点")
    body.extend(
        [
            "",
            f"依据 {moment:%Y-%m-%d %H:%M:%S}（北京时间）的工作台账本及收盘估值。",
            "待确认卖出的回款不计入可用现金。资金和成交更新后，建议数量可能调整。",
            "请复核券商余额、持仓及实际成交。工作台不会自动下单。",
            "https://121.41.8.181/#trades",
        ]
    )
    email.set_content("\n".join(body))
    return email


def timely(day, moment):
    return day > moment.date().isoformat() or (
        day == moment.date().isoformat() and (moment.hour, moment.minute) < (9, 30)
    )


class Alerts:
    def __init__(self, ledger, config=None):
        self.ledger, self.config = ledger, config
        with ledger.transaction() as db:
            # The server may have accepted the message before a crash. Never resend blindly.
            db.execute(
                "UPDATE advice SET mail_state='unknown' WHERE mail_state='sending'"
            )
            if config:
                db.execute(
                    "INSERT OR IGNORE INTO alert_settings VALUES(1,?)",
                    (bool(config.get("enabled", False)),),
                )

    def active(self, db):
        return bool(
            self.config
            and db.execute("SELECT enabled FROM alert_settings WHERE id=1").fetchone()[
                0
            ]
        )

    def state(self):
        address = ""
        if self.config:
            local, domain = self.config["recipient"].split("@")
            address = (
                local[:1]
                + "***"
                + (local[-2:] if len(local) > 4 else "")
                + "@"
                + domain
            )
        with self.ledger.transaction(write=False) as db:
            return dict(
                configured=bool(self.config), enabled=self.active(db), recipient=address
            )

    def toggle(self, enable):
        require(self.config and type(enable) is bool, "尚未配置提醒邮箱或操作无效")
        if enable:
            try:
                with connect(self.config) as client:
                    require(client.noop()[0] == 250, "邮件服务器暂不可用")
            except smtplib.SMTPAuthenticationError:
                raise ValueError(
                    "发信邮箱登录失败，请核对服务器保存的邮箱授权码"
                ) from None
            except OSError:
                raise ValueError("暂时无法连接邮件服务器，请稍后再试") from None
        with self.ledger.transaction() as db:
            db.execute("UPDATE alert_settings SET enabled=? WHERE id=1", (enable,))
            if enable:
                db.execute("""UPDATE advice SET mail_state='queued',attempts=0,retry_at=0
                              WHERE mail_state='failed'""")

    def next_trade(self, moment):
        with self.ledger.transaction(write=False) as db:
            if not self.active(db):
                return None
            pending = db.execute(
                """
               SELECT t.id, t.day FROM trades t JOIN advice a ON t.id=a.trade_id
               WHERE t.status='pending' AND a.mail_state='queued' AND a.retry_at<=?
               ORDER BY t.day,t.symbol,t.id
            """,
                (int(moment.timestamp()),),
            ).fetchall()
        for t in pending:
            if timely(t["day"], moment):
                return t["id"]
            with self.ledger.transaction() as db:
                db.execute(
                    "UPDATE advice SET mail_state='expired' WHERE trade_id=? AND mail_state='queued'",
                    (t["id"],),
                )
        return None

    def claim(self, key, moment):
        # Recheck the latest sizing after connecting, so a simultaneous fill wins.
        with self.ledger.transaction() as db:
            if not self.active(db):
                return None
            t = db.execute(
                """
                SELECT t.*,a.explanation,a.reserved FROM trades t JOIN advice a ON t.id=a.trade_id
                WHERE t.id=? AND t.status='pending' AND a.mail_state='queued'
            """,
                (key,),
            ).fetchone()
            if not t or not timely(t["day"], moment):
                return None
            db.execute(
                """UPDATE advice SET mail_state='sending',mail_qty=?,mail_price=?
                     WHERE trade_id=?""",
                (t["planned_qty"], t["planned_price"], key),
            )
            return dict(t, name=self.ledger.context["market"][t["symbol"]]["name"])

    def deliver(self):
        key = self.next_trade(now())
        if key is None:
            return False
        submitting = accepted = False
        state = "failed"
        try:
            with connect(self.config) as client:
                moment = now()
                row = self.claim(key, moment)
                if not row:
                    return False
                mail = message(self.config, row, moment)
                submitting = True
                client.send_message(mail)
                accepted = True
        except (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused) as exc:
            # A 4xx reply explicitly rejects this attempt, so a retry is safe.
            if 400 <= getattr(exc, "smtp_code", 0) < 500:
                state = "queued"
        except Exception:
            state = "unknown" if submitting else "queued"
        if accepted:
            state = "sent"
        with self.ledger.transaction() as db:
            attempts = (
                db.execute(
                    "SELECT attempts FROM advice WHERE trade_id=?", (key,)
                ).fetchone()[0]
                + 1
            )
            if state == "queued" and attempts >= 4:
                state = "failed"
            db.execute(
                """UPDATE advice SET mail_state=?,mailed_at=?,attempts=?,retry_at=? WHERE trade_id=?""",
                (
                    state,
                    now().isoformat() if accepted else None,
                    attempts,
                    int(now().timestamp()) + min(1800, 30 * 4 ** min(attempts - 1, 3)),
                    key,
                ),
            )
        return True
