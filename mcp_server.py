import asyncio
import json
import re
import sys
import tempfile
import urllib.request
from pathlib import Path

import app as dbg_app

BASE_URL = "http://127.0.0.1:8765"
UI_LOG_KEYWORDS = (
    "[iosdebugger][ui]",
    "[iosdebugger][uitree]",
    "logiosdebuggerui",
    "logffp_ui",
    "dpi scale data",
    "iphone duo layout diag",
    "wbp_",
    "dpiscale",
    "safezone",
    "hinge=",
)

TOOLS = [
    {
        "name": "list_ios_devices",
        "description": "List connected USB iOS devices (UDID, name, iOS version).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_ios_apps",
        "description": "List installed user apps on the connected iPhone.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "take_ios_screenshot",
        "description": "Capture a PNG screenshot from the connected iPhone and save it to output_path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_path": {
                    "type": "string",
                    "description": "Absolute path to save the PNG screenshot (default: D:\\Debugger\\latest_screenshot.png)",
                }
            },
        },
    },
    {
        "name": "get_ios_logs",
        "description": "Fetch recent syslog lines from the running iOSDebugger backend (127.0.0.1:8765).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app_filter": {"type": "string", "description": "Optional app/process name filter"},
                "limit": {"type": "integer", "description": "Max lines to return (default 50)"},
            },
        },
    },
    {
        "name": "list_ios_crashes",
        "description": "List .ips / .crash files on the connected iPhone, sorted newest first with crash date.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "read_ios_crash",
        "description": "Pull and read an .ips / .crash report from the connected iPhone so AI can inspect crash date, exception, and stack trace directly.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Crash filename (e.g. /FamilyFeud-2026-12-15-112752.ips). Defaults to newest crash."},
                "max_lines": {"type": "integer", "description": "Max lines of content_preview to return (default 120)"},
            },
        },
    },
    {
        "name": "read_ios_crash_log",
        "description": "Pull and read the contents of a .ips / .crash file from the connected iPhone (defaults to latest matching app_filter).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "Optional exact filename from list_ios_crashes."},
                "app_filter": {"type": "string", "description": "Optional substring filter when filename is omitted (default: FamilyFeud)."},
                "max_chars": {"type": "integer", "description": "Max characters of crash log text to return (500-40000, default 8000)."},
            },
        },
    },
    {
        "name": "get_duo_hardware_state",
        "description": "Get live foldable / orientation hardware state from iOSDebugger (/duo-state).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_saved_screenshots",
        "description": "List saved screenshots from iOSDebugger Gallery with optional app/date/hour/mode filters.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "Filter by app name"},
                "date": {"type": "string", "description": "Filter by date YYYY-MM-DD"},
                "hour": {"type": "string", "description": "Filter by hour HH (00-23)"},
                "mode": {"type": "string", "description": "Filter by mode (e.g. open_l, open_p, closed, tent, book, tabletop)"},
                "limit": {"type": "integer", "description": "Max items to return (default 20)"},
            },
        },
    },
    {
        "name": "get_ue_ui_logs",
        "description": "Fetch syslog lines filtered specifically to Unreal Engine UI debug output ([iOSDebugger][UI], SafeZone, DPIScale, WBP_).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Max lines to return (default 40)"},
            },
        },
    },
    {
        "name": "get_ai_debug_bundle",
        "description": "One-shot AI debugging bundle: hardware posture/hinge state, current app, UE UI logs, recent error logs, and latest screenshots (optionally captures a live screenshot).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "capture_live": {"type": "boolean", "description": "Capture a fresh live screenshot to latest_screenshot.png (default false)"},
                "log_limit": {"type": "integer", "description": "Max UE UI log lines to include (default 20)"},
            },
        },
    },
    {
        "name": "get_build_status",
        "description": "Get live IOSDashboard Build/Cook/Package pipeline status, step states, percentage, and Before/After storage delta.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_build_logs",
        "description": "Read live IOSDashboard Build/Cook/Package logs directly (default last 120 lines).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {"type": "integer", "description": "Log sequence offset (default 0)"},
                "limit": {"type": "integer", "description": "Max lines to return (default 120)"},
            },
        },
    },
    {
        "name": "get_build_preflight",
        "description": "Run IOSDashboard Pre-Flight checks (uproject, storage, active conflicts, uatobj duplicates, RAM, Multi-Xcode/Metal JMT-5627).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string", "description": "Profile id (default FamilyFeud)"},
                "platform": {"type": "string", "description": "IOS | TVOS | VisionOS | Mac | Win64 (default IOS)"},
                "action": {"type": "string", "description": "package | cook | engine (default package)"},
            },
        },
    },
    {
        "name": "get_build_storage",
        "description": "Check live Mac and Windows free/used storage via IOSDashboard.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Optional Windows path hint for drive lookup"},
            },
        },
    },
    {
        "name": "get_active_build_jobs",
        "description": "Check active Cook/Package/Compile processes on Windows and Mac.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_build_profiles",
        "description": "List all registered Unreal Engine project profiles in IOSDashboard.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "start_build",
        "description": "Start a modular Build, Cook, or Package job via IOSDashboard.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile": {"type": "string", "description": "Profile id (default FamilyFeud)"},
                "platform": {"type": "string", "description": "IOS | TVOS | VisionOS | Mac | Win64"},
                "config": {"type": "string", "description": "Development | Shipping | Test (default Development)"},
                "action": {"type": "string", "description": "package | cook | engine (default package)"},
            },
        },
    },
    {
        "name": "stop_build",
        "description": "Stop the running local or remote Mac build/cook/package job.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_app_version",
        "description": "Check running IOSDashboard version vs latest built dist_dashboard_v* EXE on disk.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "restart_app",
        "description": "Restart IOSDashboard cleanly and auto-switch to the latest dist_dashboard_v* EXE if available.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_mac_config",
        "description": "Read current modular Mac SSH connection config (host, user, port, key_path, mac_work_root, mac_engine_root).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "set_mac_config",
        "description": "Update modular Mac SSH connection config for connecting any Mac build machine.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "user": {"type": "string"},
                "port": {"type": "integer"},
                "key_path": {"type": "string"},
                "mac_work_root": {"type": "string"},
                "mac_engine_root": {"type": "string"},
            },
        },
    },
    {
        "name": "ui_control",
        "description": "Control the live IOSDashboard UI: switch tabs (viewport|shots|build|mcp), click buttons by CSS selector, set input/select values, or show a toast so the user sees AI actions live.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "description": "navigate | click | set_value | toast"},
                "target": {"type": "string", "description": "Tab name for navigate, or CSS selector for click/set_value"},
                "value": {"type": "string", "description": "Value for set_value or message for toast"},
            },
            "required": ["type"],
        },
    },
]


_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _fetch_json(path: str, timeout: float = 10.0) -> dict:
    with _LOCAL_OPENER.open(f"{BASE_URL}{path}", timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _post_json(path: str, payload: dict, timeout: float = 10.0) -> dict:
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _filter_ui_lines(lines: list[str], limit: int) -> list[str]:
    matched = [ln for ln in lines if any(k in ln.lower() for k in UI_LOG_KEYWORDS)]
    return matched[-limit:]


def _crash_dt_key(s: str) -> str:
    m = re.search(r"(\d{4}-\d{2}-\d{2}-\d{6})", s)
    return m.group(1) if m else ""


def _crash_fmt_dt(s: str) -> str:
    m = re.search(r"(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})(\d{2})", s)
    return f"{m.group(1)} {m.group(2)}:{m.group(3)}:{m.group(4)}" if m else ""


def _read_crash_report(name: str | None = None, max_lines: int = 120) -> dict:
    crashes = sorted(asyncio.run(dbg_app._list_crashes_async()), key=_crash_dt_key, reverse=True)
    if not crashes:
        return {"error": "Tidak ada file crash di iPhone."}
    target_name = name or crashes[0]
    with tempfile.TemporaryDirectory() as td:
        asyncio.run(dbg_app._pull_crash_async(target_name, td))
        files = list(Path(td).rglob("*"))
        fp = next((f for f in files if f.is_file()), None)
        if not fp:
            return {"error": f"Gagal membaca file crash: {target_name}"}
        raw_lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
    header = {}
    if raw_lines and raw_lines[0].lstrip().startswith("{"):
        try:
            header = json.loads(raw_lines[0])
        except Exception:
            pass
    return {
        "name": target_name,
        "date": header.get("timestamp") or _crash_fmt_dt(target_name),
        "app_name": header.get("app_name", ""),
        "os_version": header.get("os_version", ""),
        "total_lines": len(raw_lines),
        "content_preview": "\n".join(raw_lines[:max_lines]),
    }


def call_tool(name: str, args: dict):
    if name == "list_ios_devices":
        return dbg_app.get_connected_devices()
    if name == "list_ios_apps":
        return dbg_app.get_installed_apps()
    if name == "take_ios_screenshot":
        out = Path(args.get("output_path") or r"D:\Debugger\latest_screenshot.png")
        out.parent.mkdir(parents=True, exist_ok=True)
        data, ctype, ow, oh = dbg_app.capture_screenshot_bytes()
        out.write_bytes(data)
        return {"saved": str(out), "bytes": len(data), "width": ow, "height": oh, "content_type": ctype}
    if name == "get_ios_logs":
        app_filter = (args.get("app_filter") or "").lower()
        limit = int(args.get("limit") or 50)
        payload = _fetch_json("/logs?since=0")
        lines = [item["line"] for item in payload.get("logs", [])]
        if app_filter:
            lines = [ln for ln in lines if app_filter in ln.lower()]
        return {"current_app": payload.get("current_app", ""), "lines": lines[-limit:]}
    if name == "read_ios_crash_log":
        filename = (args.get("filename") or "").strip()
        app_filter = (args.get("app_filter") if args.get("app_filter") is not None else "FamilyFeud").strip().lower()
        max_chars = max(500, min(40000, int(args.get("max_chars") or 8000)))
        if not filename:
            files = asyncio.run(dbg_app._list_crashes_async())
            if not files:
                raise RuntimeError("No .ips / .crash files found on device.")
            matched = [f for f in files if app_filter and app_filter in f.lower()]
            filename = (matched or files)[-1]
        out_dir = Path(r"D:\Debugger\crashes")
        out_dir.mkdir(parents=True, exist_ok=True)
        asyncio.run(dbg_app._pull_crash_async(filename, str(out_dir)))
        saved_path = out_dir / Path(filename).name
        text = saved_path.read_text(encoding="utf-8", errors="replace")
        return {
            "filename": filename,
            "saved": str(saved_path),
            "total_chars": len(text),
            "truncated": len(text) > max_chars,
            "content": text[:max_chars],
        }
    if name == "list_ios_crashes":
        crashes = sorted(asyncio.run(dbg_app._list_crashes_async()), key=_crash_dt_key, reverse=True)
        return [{"name": c, "date": _crash_fmt_dt(c)} for c in crashes]
    if name == "read_ios_crash":
        return _read_crash_report(args.get("name"), int(args.get("max_lines") or 120))
    if name == "get_duo_hardware_state":
        return _fetch_json("/duo-state")
    if name == "list_saved_screenshots":
        payload = _fetch_json("/shots")
        items = payload.get("items", [])
        app_f = (args.get("app") or "").strip().lower()
        date_f = (args.get("date") or "").strip()
        hour_f = (args.get("hour") or "").strip().zfill(2) if args.get("hour") else ""
        mode_f = (args.get("mode") or "").strip().lower()
        limit = int(args.get("limit") or 20)
        filtered = []
        for it in items:
            ts = it.get("timestamp") or ""
            if app_f and app_f != (it.get("app") or "").lower():
                continue
            if date_f and ts[:10] != date_f:
                continue
            if hour_f and ts[11:13] != hour_f:
                continue
            if mode_f and mode_f != (it.get("mode") or "").lower():
                continue
            filtered.append(it)
            if len(filtered) >= limit:
                break
        return {"root": payload.get("root", ""), "count": len(filtered), "items": filtered}
    if name == "get_ue_ui_logs":
        limit = int(args.get("limit") or 40)
        payload = _fetch_json("/logs?since=0")
        lines = [item["line"] for item in payload.get("logs", [])]
        return {"current_app": payload.get("current_app", ""), "lines": _filter_ui_lines(lines, limit)}
    if name == "get_ai_debug_bundle":
        log_limit = int(args.get("log_limit") or 20)
        capture_live = bool(args.get("capture_live", False))
        bundle: dict = {
            "hardware_state": {},
            "current_app": "",
            "ue_ui_logs": [],
            "recent_error_logs": [],
            "recent_screenshots": [],
        }
        try:
            bundle["hardware_state"] = _fetch_json("/duo-state")
        except Exception as exc:
            bundle["hardware_state_error"] = str(exc)
        try:
            logs_payload = _fetch_json("/logs?since=0")
            cur_app = logs_payload.get("current_app", "")
            bundle["current_app"] = cur_app
            all_lines = [item["line"] for item in logs_payload.get("logs", [])]
            bundle["ue_ui_logs"] = _filter_ui_lines(all_lines, log_limit)
            app_l = cur_app.lower()
            err_lines = [
                ln for ln in all_lines
                if (not app_l or app_l in ln.lower())
                and any(k in ln.lower() for k in ("error", "warn", "assert", "crash"))
            ]
            bundle["recent_error_logs"] = err_lines[-10:]
        except Exception as exc:
            bundle["logs_error"] = str(exc)
        try:
            shots_payload = _fetch_json("/shots")
            bundle["recent_screenshots"] = shots_payload.get("items", [])[:5]
        except Exception as exc:
            bundle["screenshots_error"] = str(exc)
        try:
            crashes = sorted(asyncio.run(dbg_app._list_crashes_async()), key=_crash_dt_key, reverse=True)
            bundle["recent_crashes"] = [{"name": c, "date": _crash_fmt_dt(c)} for c in crashes[:5]]
        except Exception as exc:
            bundle["crashes_error"] = str(exc)
        if capture_live:
            try:
                out = Path(r"D:\Debugger\latest_screenshot.png")
                out.parent.mkdir(parents=True, exist_ok=True)
                data, ctype, ow, oh = dbg_app.capture_screenshot_bytes()
                out.write_bytes(data)
                bundle["live_screenshot"] = {
                    "saved": str(out), "bytes": len(data), "width": ow, "height": oh, "content_type": ctype,
                }
            except Exception as exc:
                bundle["live_screenshot_error"] = str(exc)
        return bundle
    if name == "get_build_status":
        return _fetch_json("/build/status")
    if name == "get_build_logs":
        since = int(args.get("since") or 0)
        limit = int(args.get("limit") or 120)
        data = _fetch_json(f"/build/logs?since={since}")
        logs = data.get("logs", [])
        return {"count": len(logs), "logs": logs[-limit:]}
    if name == "get_build_preflight":
        import urllib.parse as _up
        q = _up.urlencode({
            "profile": args.get("profile") or "FamilyFeud",
            "platform": args.get("platform") or "IOS",
            "action": args.get("action") or "package",
        })
        return _fetch_json(f"/build/preflight?{q}", timeout=15.0)
    if name == "get_build_storage":
        import urllib.parse as _up
        q = _up.urlencode({"path": args.get("path") or ""})
        return _fetch_json(f"/build/storage?{q}", timeout=15.0)
    if name == "get_active_build_jobs":
        return _fetch_json("/build/active", timeout=15.0)
    if name == "list_build_profiles":
        return _fetch_json("/build/profiles")
    if name == "start_build":
        return _post_json("/build/start", {
            "profile": args.get("profile") or "FamilyFeud",
            "platform": args.get("platform") or "IOS",
            "config": args.get("config") or "Development",
            "action": args.get("action") or "package",
        })
    if name == "stop_build":
        return _post_json("/build/stop", {})
    if name == "get_app_version":
        return _fetch_json("/app/version")
    if name == "restart_app":
        return _post_json("/app/restart", {})
    if name == "get_mac_config":
        return _fetch_json("/build/config/mac")
    if name == "set_mac_config":
        return _post_json("/build/config/mac", args)
    if name == "ui_control":
        return _post_json("/ui/command", args)
    raise ValueError(f"Unknown tool: {name}")


def main():
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        req = json.loads(raw)
        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}

        if req_id is None:
            continue

        try:
            if method == "initialize":
                result = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "ios-debugger", "version": "0.2.0"},
                }
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                out = call_tool(params.get("name", ""), params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]}
            else:
                result = {}
            resp = {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}

        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
