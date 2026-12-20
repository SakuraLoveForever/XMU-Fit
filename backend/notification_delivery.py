"""Bounded notification transports. Results describe provider acceptance only."""
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
import requests


def smtp_config(raw, previous=None):
    if not isinstance(raw, dict):
        raise ValueError('邮件设置格式错误')
    previous = previous or {}
    allowed = {'host', 'port', 'security', 'username', 'sender', 'recipient', 'password'}
    if set(raw) - allowed:
        raise ValueError('邮件设置格式错误')
    result = dict(previous)
    result.update({k: v for k, v in raw.items() if k != 'password'})
    for key in ('host', 'username', 'sender', 'recipient'):
        value = result.get(key, '')
        if not isinstance(value, str) or any(c in value for c in '\r\n\x00'):
            raise ValueError('邮件设置包含无效字符')
        result[key] = value.strip()
    result['security'] = result.get('security', 'ssl')
    if result['security'] not in ('ssl', 'starttls'):
        raise ValueError('邮件连接必须使用 SSL 或 STARTTLS')
    port = result.get('port', 465 if result['security'] == 'ssl' else 587)
    if isinstance(port, bool) or not str(port).isdigit() or not 1 <= int(port) <= 65535:
        raise ValueError('邮件端口格式错误')
    result['port'] = int(port)
    password = raw.get('password')
    if password is not None and not isinstance(password, str):
        raise ValueError('邮件授权码格式错误')
    changed = any(result.get(k) != previous.get(k) for k in allowed - {'password'})
    result['password'] = password if password else ('' if changed else previous.get('password', ''))
    return result


def validate_smtp(config):
    if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?', config.get('host', '')):
        raise ValueError('请填写有效的 SMTP 服务器地址')
    for key in ('sender', 'recipient'):
        if not re.fullmatch(r'[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+', config.get(key, '')):
            raise ValueError('请填写有效的发件和收件邮箱')
    if not config.get('username') or not config.get('password'):
        raise ValueError('请填写 SMTP 账号和授权码')


def email_send(config, title, text, expires_at=None):
    attempted = False
    try:
        validate_smtp(config)
        if expires_at is not None and time.time()>=expires_at:return 'suppressed'
        if not isinstance(title, str) or any(c in title for c in '\r\n\x00'):
            return 'rejected'
        message = EmailMessage()
        message['Subject'] = title
        message['From'] = config['sender']
        message['To'] = config['recipient']
        message.set_content(text)
        context = ssl.create_default_context()
        if config['security'] == 'ssl':
            client = smtplib.SMTP_SSL(config['host'], config['port'], timeout=8, context=context)
        else:
            client = smtplib.SMTP(config['host'], config['port'], timeout=8)
        try:
            client.ehlo()
            if config['security'] == 'starttls':
                client.starttls(context=context)
                client.ehlo()
            client.login(config['username'], config['password'])
            if expires_at is not None and time.time()>=expires_at:return 'suppressed'
            attempted = True
            refused = client.send_message(message)
            return 'rejected' if refused else 'accepted'
        finally:
            try:
                client.quit()
            except Exception:
                client.close()
    except smtplib.SMTPAuthenticationError:
        return 'rejected'
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused):
        return 'rejected'
    except smtplib.SMTPDataError as error:
        return 'retry' if 400 <= error.smtp_code < 500 else 'rejected'
    except ValueError:
        return 'rejected'
    except Exception:
        return 'unknown' if attempted else 'retry'


def serverchan_url(sendkey):
    if not isinstance(sendkey, str):
        raise ValueError('Server 酱 SendKey 格式错误')
    third = re.fullmatch(r'sctp([0-9]{1,20})t[A-Za-z0-9_-]{8,256}', sendkey)
    if third:
        return 'https://' + third[1] + '.push.ft07.com/send/' + sendkey + '.send'
    if re.fullmatch(r'SCT[A-Za-z0-9_-]{8,256}', sendkey):
        return 'https://sctapi.ftqq.com/' + sendkey + '.send'
    raise ValueError('Server 酱 SendKey 格式错误')


def serverchan_send(sendkey, title, text, expires_at=None):
    try:
        url = serverchan_url(sendkey)
        if not isinstance(title, str) or any(c in title for c in '\r\n\x00'):
            return 'rejected'
    except ValueError:
        return 'rejected'
    try:
        if expires_at is not None and time.time()>=expires_at:return 'suppressed'
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(url, data={'title': title[:120], 'desp': text}, timeout=(3, 8), allow_redirects=False)
            if response.status_code != 200:
                return 'unknown'
            body = response.json()
        if not isinstance(body, dict) or type(body.get('code')) is not int:
            return 'unknown'
        return 'accepted' if body['code'] == 0 else 'rejected'
    except Exception:
        return 'unknown'
