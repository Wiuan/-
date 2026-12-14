#!/usr/bin/env python3
"""票星球余票监控：电脑静音弹窗 + 手机 ntfy 推送。不下单、不响铃。"""

from __future__ import annotations

import json
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
STATE_PATH = ROOT / "state.json"
UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1"
)
CTX = ssl.create_default_context()


def load_config() -> dict:
    with CONFIG_PATH.open(encoding="utf-8") as f:
        cfg = json.load(f)
    for key in ("show_id", "session_id", "ntfy_topic"):
        if not cfg.get(key):
            raise SystemExit(f"config.json 缺少 {key}")
    cfg["interval_seconds"] = max(60, int(cfg.get("interval_seconds", 60)))
    cfg["min_count"] = max(1, int(cfg.get("min_count", 1)))
    cfg["ntfy_server"] = (cfg.get("ntfy_server") or "https://ntfy.sh").rstrip("/")
    return cfg


def http_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_static_names(cfg: dict) -> dict[str, str]:
    url = (
        "https://m.piaoxingqiu.com/cyy_gatewayapi/show/pub/v3/show/"
        f"{cfg['show_id']}/show_session/{cfg['session_id']}/seat_plans_static_data"
    )
    data = http_json(url)
    if data.get("statusCode") != 200:
        raise RuntimeError(f"票档名称接口失败: {data}")
    names: dict[str, str] = {}
    for plan in (data.get("data") or {}).get("seatPlans") or []:
        sid = plan.get("seatPlanId")
        if not sid:
            continue
        label = plan.get("seatPlanName") or str(plan.get("originalPrice") or sid)
        names[sid] = label
    return names


def fetch_inventory(cfg: dict) -> dict[str, int]:
    url = (
        "https://m.piaoxingqiu.com/cyy_gatewayapi/show/pub/v3/show/"
        f"{cfg['show_id']}/show_session/{cfg['session_id']}/seat_plans_dynamic_data"
    )
    data = http_json(url)
    if data.get("statusCode") != 200:
        raise RuntimeError(f"余票接口失败: {data}")
    counts: dict[str, int] = {}
    for plan in (data.get("data") or {}).get("seatPlans") or []:
        sid = plan.get("seatPlanId")
        if not sid:
            continue
        counts[sid] = int(plan.get("canBuyCount") or 0)
    return counts


def load_state() -> dict:
    if not STATE_PATH.exists():
        return {}
    try:
        with STATE_PATH.open(encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    with STATE_PATH.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def _xml_escape(s: str) -> str:
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def windows_toast(title: str, body: str, url: str) -> None:
    """Windows 10/11 静音 Toast（不响铃）。"""
    import subprocess

    title_x = _xml_escape(title)
    body_x = _xml_escape(body.replace("\n", " · "))
    url_x = _xml_escape(url)

    ps = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = @"
<toast launch="{url_x}">
  <visual>
    <binding template="ToastGeneric">
      <text>{title_x}</text>
      <text>{body_x}</text>
    </binding>
  </visual>
  <audio silent="true" />
  <actions>
    <action content="打开购票页" activationType="protocol" arguments="{url_x}" />
  </actions>
</toast>
"@
$doc = New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml($xml)
$toast = [Windows.UI.Notifications.ToastNotification]::new($doc)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("pxq-ningbo-watch").Show($toast)
"""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        err = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(err or f"powershell exit {result.returncode}")


def ntfy_push(cfg: dict, title: str, body: str) -> None:
    # JSON publish 避免 HTTP 头的中文编码问题
    message = {
        "topic": cfg["ntfy_topic"],
        "title": title,
        "message": body,
        "priority": 4,
        "tags": ["ticket"],
        "click": cfg["buy_url"],
    }
    data = json.dumps(message, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        cfg["ntfy_server"],
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": UA},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20, context=CTX) as resp:
            resp.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"ntfy 推送失败 HTTP {e.code}: {e.read()[:200]!r}") from e


def format_available(names: dict[str, str], counts: dict[str, int], min_count: int) -> list[str]:
    lines = []
    for sid, count in sorted(counts.items(), key=lambda x: names.get(x[0], x[0])):
        if count >= min_count:
            label = names.get(sid, sid)
            lines.append(f"{label} ×{count}")
    return lines


def notify(cfg: dict, lines: list[str]) -> None:
    title = "票星球有票了"
    body = f"{cfg['show_name']}\n" + "\n".join(lines) + f"\n立刻去下单付款"
    print(f"[{now()}] 通知: {body.replace(chr(10), ' | ')}")
    try:
        windows_toast(title, body, cfg["buy_url"])
    except Exception as e:  # noqa: BLE001
        print(f"[{now()}] 电脑弹窗失败: {e}")
    try:
        ntfy_push(cfg, title, body)
        print(f"[{now()}] 手机推送已发送 (ntfy topic={cfg['ntfy_topic']})")
    except Exception as e:  # noqa: BLE001
        print(f"[{now()}] 手机推送失败: {e}")


def now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def once(cfg: dict, names: dict[str, str], *, force_notify: bool = False) -> None:
    counts = fetch_inventory(cfg)
    available = format_available(names, counts, cfg["min_count"])
    total = sum(counts.values())
    print(f"[{now()}] 余票合计={total}  可买档位={available or '无'}")

    state = load_state()
    prev = {k: int(v) for k, v in (state.get("counts") or {}).items()}
    primed = bool(state.get("primed"))

    appeared: list[str] = []
    for sid, count in counts.items():
        before = prev.get(sid, 0)
        if count >= cfg["min_count"] and before < cfg["min_count"]:
            label = names.get(sid, sid)
            appeared.append(f"{label} ×{count}")

    if force_notify:
        notify(cfg, available or ["（测试推送，当前可能无票）"])
    elif not primed:
        print(f"[{now()}] 首轮只建基线，不推送")
    elif appeared:
        notify(cfg, appeared)

    save_state(
        {
            "primed": True,
            "counts": counts,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "last_available": available,
        }
    )


def main() -> None:
    cfg = load_config()
    args = set(sys.argv[1:])
    print(f"监控: {cfg['show_name']}")
    print(f"间隔: {cfg['interval_seconds']}s | 手机 topic: {cfg['ntfy_topic']}")
    print(f"购票页: {cfg['buy_url']}")
    print("Ctrl+C 停止。不下单、不响铃。\n")

    names = fetch_static_names(cfg)
    print(f"票档: {', '.join(names.values())}\n")

    if "--test-notify" in args:
        once(cfg, names, force_notify=True)
        return
    if "--once" in args:
        once(cfg, names)
        return

    while True:
        try:
            once(cfg, names)
        except Exception as e:  # noqa: BLE001
            print(f"[{now()}] 本轮失败，稍后重试: {e}")
        time.sleep(cfg["interval_seconds"])


if __name__ == "__main__":
    main()
