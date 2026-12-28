import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

if getattr(sys, "frozen", False):
    _cand = Path(r"D:\Debugger")
    BASE_DIR = _cand if _cand.exists() else Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent
CONFIG_DIR = BASE_DIR / "config"
PROFILES_DIR = BASE_DIR / "profiles"
LOGS_DIR = BASE_DIR / "logs"

DEFAULT_MAC = {
    "host": "",
    "user": "",
    "port": 22,
    "key_path": "",
    "mac_work_root": "~/UE5/Builds",
    "mac_engine_root": "/Users/Shared/Epic Games/UE_5.8",
}

DEFAULT_PROFILE = {
    "id": "FamilyFeud",
    "name": "FamilyFeud",
    "uproject": r"D:\FFP\p4\FamilyFeud\FamilyFeud.uproject",
    "win_engine_root": r"D:\FFP\p4",
    "engine": "UE 5.8",
    "platform": "IOS",
    "config": "Development",
    "target": "FamilyFeud",
    "post_action": "pull",
    "artifact_out": r"D:\MacBuildBridge\artifacts\FamilyFeud",
}

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    mac_fp = CONFIG_DIR / "mac.json"
    if not mac_fp.exists():
        mac_fp.write_text(json.dumps(DEFAULT_MAC, indent=2), encoding="utf-8")
    ff_fp = PROFILES_DIR / "FamilyFeud.json"
    if not ff_fp.exists():
        ff_fp.write_text(json.dumps(DEFAULT_PROFILE, indent=2), encoding="utf-8")


def _auto_ue_key_path(host: str, user: str) -> str:
    appdata = os.environ.get("APPDATA", "")
    if not appdata or not host or not user:
        return ""
    cand = Path(appdata) / "Unreal Engine" / "UnrealBuildTool" / "SSHKeys" / host / user / "RemoteToolChainPrivate.key"
    return str(cand) if cand.exists() else ""


def load_mac_config() -> dict:
    ensure_dirs()
    try:
        cfg = {**DEFAULT_MAC, **json.loads((CONFIG_DIR / "mac.json").read_text(encoding="utf-8"))}
    except Exception:
        cfg = dict(DEFAULT_MAC)
    if not (cfg.get("key_path") or "").strip():
        cfg["key_path"] = _auto_ue_key_path(cfg.get("host", ""), cfg.get("user", ""))
    return cfg


def save_mac_config(cfg: dict) -> dict:
    ensure_dirs()
    merged = {**load_mac_config(), **cfg}
    (CONFIG_DIR / "mac.json").write_text(json.dumps(merged, indent=2), encoding="utf-8")
    return merged


def list_profiles() -> list[dict]:
    ensure_dirs()
    out = []
    for fp in sorted(PROFILES_DIR.glob("*.json")):
        try:
            out.append(json.loads(fp.read_text(encoding="utf-8")))
        except Exception as exc:
            with self.lock:
                self._last_probe_ok = False
                self._last_probe_note = f"Probe error: {str(exc)[:80]}"
    return out


def save_profile(prof: dict) -> dict:
    ensure_dirs()
    pid = re.sub(r"[^A-Za-z0-9._-]+", "_", prof.get("id") or prof.get("name") or "Project")
    prof["id"] = pid
    prof.setdefault("name", pid)
    (PROFILES_DIR / f"{pid}.json").write_text(json.dumps(prof, indent=2), encoding="utf-8")
    return prof


def _ssh_base(mac: dict) -> list[str]:
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-p", str(mac.get("port", 22))]
    key = (mac.get("key_path") or "").strip()
    if key:
        cmd.extend(["-i", os.path.expanduser(key)])
    cmd.append(f"{mac['user']}@{mac['host']}")
    return cmd


def mac_doctor(mac: dict | None = None) -> dict:
    mac = mac or load_mac_config()
    remote_cmd = "hostname && df -h / | tail -n 1 && xcodebuild -version | head -n 2 && which rsync"
    try:
        r = subprocess.run(
            _ssh_base(mac) + [remote_cmd],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
        if r.returncode != 0:
            return {"ok": False, "host": mac["host"], "user": mac["user"], "error": (r.stderr or r.stdout).strip()}
        lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
        return {
            "ok": True,
            "host": mac["host"],
            "user": mac["user"],
            "hostname": lines[0] if len(lines) > 0 else mac["host"],
            "disk": lines[1] if len(lines) > 1 else "",
            "xcode": " | ".join(lines[2:4]) if len(lines) > 2 else "",
            "rsync": lines[-1] if lines else "",
        }
    except Exception as exc:
        return {"ok": False, "host": mac["host"], "user": mac["user"], "error": str(exc)}


def register_uproject(uproject_path: str) -> dict:
    p = Path(uproject_path)
    if not p.is_file() or p.suffix.lower() != ".uproject":
        raise ValueError(f"File .uproject tidak valid: {uproject_path}")
    engine_ver = "UE"
    try:
        meta = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        assoc = str(meta.get("EngineAssociation") or "").strip()
        if assoc:
            engine_ver = f"UE {assoc}" if not assoc.upper().startswith("UE") else assoc
    except Exception:
        pass
    name = p.stem
    prof = {
        "id": re.sub(r"[^A-Za-z0-9._-]+", "_", name),
        "name": name,
        "uproject": str(p.resolve()),
        "engine": engine_ver,
        "platform": "IOS",
        "config": "Development",
        "target": name,
        "post_action": "pull",
        "artifact_out": str(BASE_DIR / "artifacts" / name),
    }
    return save_profile(prof)


def set_profile_output(profile_id: str, out_dir: str) -> dict:
    profs = {p["id"].lower(): p for p in list_profiles()}
    prof = profs.get((profile_id or "").lower())
    if not prof:
        raise ValueError(f"Profile tidak ditemukan: {profile_id}")
    prof["artifact_out"] = str(Path(out_dir).resolve())
    return save_profile(prof)


def set_profile_mac_output(profile_id: str, mac_dir: str) -> dict:
    profs = {p["id"].lower(): p for p in list_profiles()}
    prof = profs.get((profile_id or "").lower())
    if not prof:
        raise ValueError(f"Profile tidak ditemukan: {profile_id}")
    prof["mac_output_dir"] = mac_dir.strip()
    return save_profile(prof)


def list_mac_dirs(base_path: str = "~/UE5", mac: dict | None = None) -> dict:
    mac = mac or load_mac_config()
    safe_base = (base_path or "~").strip() or "~"
    cmd = (
        f"base={json.dumps(safe_base)}; "
        "base=\"${base/#\\~/$HOME}\"; "
        "while [ ! -d \"$base\" ] && [ \"$base\" != \"/\" ] && [ -n \"$base\" ]; do base=$(dirname \"$base\"); done; "
        "[ -d \"$base\" ] || base=\"$HOME\"; "
        "echo \"CUR:$base\"; "
        "echo \"PAR:$(dirname \"$base\")\"; "
        "ls -1d \"$base\"/*/ 2>/dev/null | head -n 60"
    )
    try:
        r = subprocess.run(
            _ssh_base(mac) + [cmd],
            capture_output=True, text=True, timeout=8, creationflags=CREATE_NO_WINDOW
        )
        cur, parent, dirs = safe_base, "/", []
        for ln in (r.stdout or "").splitlines():
            ln = ln.strip()
            if ln.startswith("CUR:"):
                cur = ln[4:]
            elif ln.startswith("PAR:"):
                parent = ln[4:]
            elif ln:
                dirs.append(ln.rstrip("/"))
        return {"ok": True, "base": safe_base, "current": cur, "parent": parent, "dirs": dirs}
    except Exception as exc:
        return {"ok": False, "base": safe_base, "current": safe_base, "parent": "/", "dirs": [], "error": str(exc)}


def create_mac_dir(parent_dir: str, folder_name: str, mac: dict | None = None) -> dict:
    mac = mac or load_mac_config()
    clean_name = re.sub(r'[\\/]+', "", (folder_name or "").strip())
    if not clean_name or clean_name in (".", ".."):
        return {"ok": False, "error": "Nama folder tidak valid"}
    base = (parent_dir or "~/UE5").strip() or "~/UE5"
    cmd = (
        f"base={json.dumps(base)}; base=\"${{base/#\\~/$HOME}}\"; "
        f"target=\"$base/{clean_name}\"; mkdir -p \"$target\" && echo \"CREATED:$target\""
    )
    try:
        r = subprocess.run(_ssh_base(mac) + [cmd], capture_output=True, text=True, timeout=8, creationflags=CREATE_NO_WINDOW)
        for ln in (r.stdout or "").splitlines():
            if ln.startswith("CREATED:"):
                return {"ok": True, "path": ln[8:].strip()}
        return {"ok": False, "error": (r.stderr or r.stdout or "Gagal buat folder Mac").strip()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def open_win_folder(folder_path: str, create: bool = False) -> dict:
    try:
        p = Path((folder_path or "").strip() or str(BASE_DIR))
        if create:
            p.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            return {"ok": False, "error": f"Folder belum ada: {p}"}
        os.startfile(str(p))
        return {"ok": True, "path": str(p)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def windows_storage(path_hint: str = "") -> dict:
    try:
        target = Path(path_hint) if path_hint else BASE_DIR
        if target.is_file():
            target = target.parent
        anchor = target.anchor or str(BASE_DIR.anchor or "C:\\")
        usage = shutil.disk_usage(anchor)
        total_gb = round(usage.total / (1024 ** 3), 1)
        used_gb = round(usage.used / (1024 ** 3), 1)
        avail_gb = round(usage.free / (1024 ** 3), 1)
        pct = round((usage.used / usage.total) * 100, 1) if usage.total > 0 else 0
        return {
            "ok": True,
            "drive": anchor,
            "total_gb": total_gb,
            "used_gb": used_gb,
            "avail_gb": avail_gb,
            "pct_used": pct,
            "summary": f"{anchor} Free {avail_gb} GB / {total_gb} GB ({pct}% terpakai)",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def mac_storage(mac: dict | None = None) -> dict:
    mac = mac or load_mac_config()
    cmd = "df -k /System/Volumes/Data 2>/dev/null || df -k /"
    try:
        r = subprocess.run(
            _ssh_base(mac) + [cmd],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=CREATE_NO_WINDOW,
        )
        if r.returncode != 0:
            return {"ok": False, "error": (r.stderr or r.stdout).strip()}
        lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
        if len(lines) < 2:
            return {"ok": False, "error": "Unexpected df output"}
        parts = lines[-1].split()
        total_kb = int(parts[1])
        used_kb = int(parts[2])
        avail_kb = int(parts[3])
        total_gb = round(total_kb / (1024 * 1024), 1)
        used_gb = round(used_kb / (1024 * 1024), 1)
        avail_gb = round(avail_kb / (1024 * 1024), 1)
        pct = round((used_kb / total_kb) * 100, 1) if total_kb > 0 else 0
        with RUNNER.lock:
            before = RUNNER.mac_disk_before_gb
            after = avail_gb if RUNNER.mac_disk_after else avail_gb
        return {
            "ok": True,
            "host": mac["host"],
            "total_gb": total_gb,
            "used_gb": used_gb,
            "avail_gb": avail_gb,
            "pct_used": pct,
            "before_avail_gb": before,
            "after_avail_gb": RUNNER.mac_disk_after_gb,
            "summary": f"Free {avail_gb} GB / {total_gb} GB ({pct}% terpakai)",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def active_jobs(mac: dict | None = None) -> dict:
    jobs: list[dict] = []
    # 1) Windows local processes
    if os.name == "nt":
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.Name -notmatch '^(powershell|pwsh)' -and $_.Name -match 'AutomationTool|UnrealEditor-Cmd|UnrealBuildTool|dotnet|cl\\.exe' -and $_.CommandLine -match 'AutomationTool|UnrealEditor-Cmd|UnrealBuildTool|RunUAT' } | Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=6, creationflags=CREATE_NO_WINDOW
            )
            if r.returncode == 0 and (r.stdout or "").strip():
                raw = json.loads(r.stdout)
                items = raw if isinstance(raw, list) else [raw]
                for it in items:
                    cmd = str(it.get("CommandLine") or "")
                    low = cmd.lower()
                    kind = "package" if any(k in low for k in ("buildcookrun", "-package", "-stage", "-archive", "xcodebuild")) else ("cook" if "-run=cook" in low or "cook" in low else "compile")
                    m_proj = re.search(r"([A-Za-z0-9_.-]+)\.uproject", cmd)
                    m_plat = re.search(r"-targetplatform=([A-Za-z0-9]+)|-platform=([A-Za-z0-9]+)", cmd, re.I)
                    jobs.append({
                        "host": "Windows",
                        "kind": kind,
                        "pid": str(it.get("ProcessId") or ""),
                        "project": m_proj.group(1) if m_proj else "",
                        "platform": (m_plat.group(1) or m_plat.group(2)) if m_plat else "",
                        "cmd": cmd[:180],
                    })
        except Exception:
            pass
    # 2) Remote Mac processes
    mac = mac or load_mac_config()
    probe = (
        "ps -ax -o pid=,args= | grep -vE 'grep|tail -|bash -c|sh -c' | "
        "grep -E 'UnrealEditor-Cmd|UnrealBuildTool|RunUAT|xcodebuild|rsync' | head -n 12"
    )
    mac_error = ""
    try:
        r = subprocess.run(
            _ssh_base(mac) + [probe],
            capture_output=True, text=True, timeout=8, creationflags=CREATE_NO_WINDOW
        )
        if r.returncode == 0:
            for ln in (r.stdout or "").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                parts = ln.split(None, 1)
                pid = parts[0] if parts else ""
                cmd = parts[1] if len(parts) > 1 else ln
                low = cmd.lower()
                if "xcodebuild" in low or "-package" in low or "-archive" in low or "-stage" in low:
                    kind = "package"
                elif "-run=cook" in low or "unrealeditor-cmd" in low:
                    kind = "cook"
                elif "rsync" in low:
                    kind = "rsync"
                else:
                    kind = "compile"
                m_proj = re.search(r"([A-Za-z0-9_.-]+)\.uproject", cmd)
                m_plat = re.search(r"-targetplatform=([A-Za-z0-9]+)|-platform=([A-Za-z0-9]+)", cmd, re.I)
                jobs.append({
                    "host": "Mac",
                    "kind": kind,
                    "pid": pid,
                    "project": m_proj.group(1) if m_proj else "",
                    "platform": (m_plat.group(1) or m_plat.group(2)) if m_plat else "",
                    "cmd": cmd[:180],
                })
        elif (r.stderr or "").strip():
            mac_error = r.stderr.strip()[:120]
    except Exception as exc:
        mac_error = str(exc)[:120]
    return {
        "ok": True,
        "cook_active": any(j["kind"] == "cook" for j in jobs),
        "package_active": any(j["kind"] == "package" for j in jobs),
        "jobs": jobs,
        "mac_error": mac_error,
    }


def preflight_check(profile: dict, platform: str = "IOS", action: str = "package", mac: dict | None = None) -> dict:
    checks: list[dict] = []
    is_win = platform == "Win64"
    est_gb = 10 if action == "cook" else (30 if action == "engine" else 20)
    uproject = profile.get("uproject", "")

    # 1. Project file exists
    if uproject and Path(uproject).is_file():
        checks.append({"ok": True, "level": "ok", "title": ".uproject ditemukan", "detail": uproject})
    else:
        checks.append({"ok": False, "level": "err", "title": ".uproject tidak ditemukan", "detail": uproject or "(kosong)"})

    # 2. Storage check (platform-scoped, incremental-aware)
    is_incremental = False
    if is_win and uproject:
        up_saved = Path(uproject).parent / "Saved"
        is_incremental = (up_saved / "Cooked" / "Windows").exists() or (up_saved / "StagedBuilds" / "Windows").exists()
        if is_incremental:
            est_gb = 3 if action == "cook" else (10 if action == "engine" else 6)
    inc_tag = "incremental" if is_incremental else "fresh"
    if is_win:
        ws = windows_storage(uproject)
        if ws.get("ok"):
            low = ws["avail_gb"] < est_gb or ws["pct_used"] > 90
            checks.append({
                "ok": not low,
                "level": "err" if low else "ok",
                "title": f"Windows Storage ({ws['drive']})",
                "detail": f"Free {ws['avail_gb']} GB / {ws['total_gb']} GB ({ws['pct_used']}%) — est. {inc_tag} ~{est_gb} GB",
            })
    else:
        ms = mac_storage(mac)
        if ms.get("ok"):
            low = ms["avail_gb"] < est_gb or ms["pct_used"] > 90
            checks.append({
                "ok": not low,
                "level": "err" if low else "ok",
                "title": f"Mac Storage ({ms['host']})",
                "detail": f"Free {ms['avail_gb']} GB / {ms['total_gb']} GB ({ms['pct_used']}%) — est. {inc_tag} ~{est_gb} GB (cache/DDC bisa lebih kecil)",
            })
        else:
            checks.append({"ok": False, "level": "err", "title": "Mac SSH Storage Gagal", "detail": ms.get("error", "Unknown")})

    # 3. Conflicting active processes (Windows UAT/Cook or Mac orphan cook)
    aj = active_jobs(mac)
    relevant = [j for j in aj.get("jobs", []) if (j["host"] == "Windows") == is_win]
    if relevant:
        desc = ", ".join(f"{j['kind']} PID {j['pid']}" for j in relevant[:3])
        checks.append({"ok": False, "level": "warn", "title": "Proses Build/Cook Lain Aktif", "detail": f"{desc} (berisiko bentrok AutomationTool / hang)"})
    else:
        checks.append({"ok": True, "level": "ok", "title": "Tidak ada proses bentrok", "detail": f"{'Windows' if is_win else 'Mac'} bersih"})

    # 4. Known duplicate uatobj/uatbin check (caused 223 CS0111/CS0579 errors in UE 5.8)
    if is_win and uproject:
        eng_root = Path(profile.get("win_engine_root") or Path(uproject).parent.parent)
        known_dups = [
            eng_root / "Engine" / "Source" / "Programs" / "Shared" / "EpicGames.Horde" / "uatobj",
            eng_root / "Engine" / "Plugins" / "Performance" / "AutomatedPerfTesting" / "Build" / "Scripts" / "uatobj",
        ]
        found_dups = [str(p) for p in known_dups if p.exists()]
        if found_dups:
            checks.append({"ok": False, "level": "err", "title": "Folder uatobj Duplikat Terdeteksi", "detail": f"Berisiko error CS0111/CS0579: {found_dups[0]}"})
        else:
            checks.append({"ok": True, "level": "ok", "title": "Bebas konflik uatobj", "detail": "EpicGames.Horde & AutomatedPerfTesting bersih"})

    # 5. Low Windows RAM warning (UBA killed PCH compiles at 34.5/36.3 GB)
    if is_win and os.name == "nt":
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "$os=Get-CimInstance Win32_OperatingSystem; [math]::Round($os.FreePhysicalMemory/1MB,1)"],
                capture_output=True, text=True, timeout=5, creationflags=CREATE_NO_WINDOW
            )
            free_gb = float((r.stdout or "0").strip().replace(",", "."))
            if 0 < free_gb < 4.0:
                checks.append({"ok": False, "level": "warn", "title": "RAM Windows Rendah", "detail": f"Sisa {free_gb} GB free — UBA bisa kill compile paralel"})
            elif free_gb >= 4.0:
                checks.append({"ok": True, "level": "ok", "title": "RAM Windows Aman", "detail": f"Sisa {free_gb} GB free"})
        except Exception:
            pass

    # 6. Mac multi-Xcode / Metal toolchain conflict check (e.g., Xcode 15.4 vs Xcode 27.2)
    if not is_win:
        try:
            mac_cfg = mac or load_mac_config()
            xc_cmd = "ls -1d /Applications/Xcode*.app 2>/dev/null; echo '---'; xcode-select -p 2>/dev/null; xcodebuild -version 2>/dev/null | head -n 1"
            xr = subprocess.run(_ssh_base(mac_cfg) + [xc_cmd], capture_output=True, text=True, timeout=8, creationflags=CREATE_NO_WINDOW)
            if xr.returncode == 0:
                out_parts = xr.stdout.split("---")
                apps = [ln.strip() for ln in out_parts[0].splitlines() if ln.strip()]
                sel_lines = [ln.strip() for ln in (out_parts[1].splitlines() if len(out_parts) > 1 else []) if ln.strip()]
                sel_path = sel_lines[0] if sel_lines else ""
                sel_ver = sel_lines[1] if len(sel_lines) > 1 else ""
                if len(apps) > 1:
                    has_154 = any("15.4" in a for a in apps)
                    if action == "cook" and has_154:
                        checks.append({
                            "ok": True,
                            "level": "ok",
                            "title": "Split-Xcode Siap (JMT-5627)",
                            "detail": "Cook otomatis pakai DEVELOPER_DIR=Xcode_15.4.app (-SkipZenStore) agar .metallib aman di iOS 15–27.1; Binary/Signing tetap Xcode 27.2.",
                        })
                    else:
                        checks.append({
                            "ok": False,
                            "level": "warn",
                            "title": f"Multi-Xcode Terdeteksi ({len(apps)} versi)",
                            "detail": f"Aktif: {sel_ver or sel_path} | Terpasang: {', '.join(Path(a).name for a in apps)} — JMT-5627: wajib Cook .metallib pakai Xcode 15.4 (hindari SIGABRT iOS 15/16), Binary/Signing pakai Xcode 27.2.",
                        })
                elif apps:
                    checks.append({"ok": True, "level": "ok", "title": "Xcode Tunggal Aman", "detail": f"{sel_ver or Path(apps[0]).name}"})
                if platform == "Mac":
                    checks.append({
                        "ok": False,
                        "level": "warn",
                        "title": "Blocker Signing macOS (Notion)",
                        "detail": "Pastikan provisioning profile macOS memiliki capability Sustained Execution & UDID Mac build machine sudah terdaftar.",
                    })
                # Reminder from Notion LOG TRACKER FFP: shader bundle + Mac signing
                checks.append({
                    "ok": False,
                    "level": "warn",
                    "title": "Wajib Bundle Shader Lengkap (.metallib/.metalmap)",
                    "detail": "Jangan copy .metallib saja tanpa .ushaderbytecode & GlobalShaderCache*.bin (cegah SIGABRT hash mismatch).",
                })
        except Exception:
            pass

    # 7. Mac Keychain ready check for signing (checks live Mac state + in-memory password)
    kc_mem = has_keychain_pass()
    kc_live = False
    kc_detail = ""
    if not is_win and action == "package":
        mac_cfg = mac or load_mac_config()
        kc_live, kc_detail = _is_mac_keychain_unlocked(mac_cfg)
        if kc_live:
            checks.append({
                "ok": True,
                "level": "ok",
                "title": "Mac Keychain Terbuka (CodeSign Siap)",
                "detail": "login.keychain-db terverifikasi terbuka di sesi SSH Mac.",
            })
        elif kc_mem:
            checks.append({
                "ok": True,
                "level": "ok",
                "title": "Mac Keychain Siap (Auto-Unlock)",
                "detail": "Password tersimpan di memori sesi — keychain otomatis dibuka saat Package.",
            })
        else:
            checks.append({
                "ok": False,
                "level": "err",
                "title": "Mac Keychain Terkunci (SSH)",
                "detail": f"login.keychain-db terkunci di sesi SSH ({kc_detail}). Isi password login Mac di bawah.",
            })
    kc_ready = kc_live or kc_mem

    has_err = any(c["level"] == "err" for c in checks)
    has_warn = any(c["level"] == "warn" for c in checks)
    return {"ok": not has_err, "has_warn": has_warn, "keychain_ready": kc_ready, "checks": checks}


def _extract_missing_engine_paths(lines: list[str], mac_up_root: str) -> list[str]:
    """Extract missing Engine/... relative paths from Mac UBT/UAT/MSBuild error output."""
    if not mac_up_root:
        return []
    root_norm = mac_up_root.rstrip("/")
    pats = [
        re.compile(r'Could not copy the file "([^"]+)" because it was not found', re.I),
        re.compile(r'The project file "([^"]+)" was not found', re.I),
        re.compile(r"Could not load project file\s+([^:\r\n]+?\.csproj)", re.I),
        re.compile(r"Could not find (?:a part of the path|file)\s+'([^']+)'", re.I),
    ]
    asm_pat = re.compile(r'Could not locate the assembly "([^",]+)', re.I)
    target_pat = re.compile(r"Couldn't find target rules file for target '([^']+)'", re.I)
    out: list[str] = []
    seen: set[str] = set()
    for ln in lines:
        for p in pats:
            m = p.search(ln)
            if not m:
                continue
            raw_p = m.group(1).strip().replace("\\", "/")
            if raw_p.startswith(root_norm + "/"):
                rel = raw_p[len(root_norm) + 1:]
                if rel.startswith("Engine/") and rel not in seen:
                    seen.add(rel)
                    out.append(rel)
        ma = asm_pat.search(ln)
        if ma:
            asm = ma.group(1).strip()
            if asm and "/" not in asm and "\\" not in asm:
                cand = f"Engine/Binaries/DotNET/{asm}.dll"
                if cand not in seen:
                    seen.add(cand)
                    out.append(cand)
        mt = target_pat.search(ln)
        if mt:
            tgt = mt.group(1).strip()
            if tgt and "/" not in tgt and "\\" not in tgt:
                cand = f"Engine/Source/Programs/{tgt}"
                if cand not in seen:
                    seen.add(cand)
                    out.append(cand)
    return out


def classify_log_line(line: str) -> str:
    low = line.lower()
    if "[upgrade]" in low or "warninglevel.error" in low:
        return "INFO"
    if any(k in low for k in ("error:", "fatal error", "build failed", "failed with exit", "exception:", " error cs", " error c", " error lnk", " error msb")):
        return "ERROR"
    if any(k in low for k in ("warning:", "warn:", "deprecated")):
        return "WARN"
    if any(k in low for k in ("succeeded", "completed", "build successful", "package done", "exitcode=0")):
        return "SUCCESS"
    return "INFO"


_MEM_KEYCHAIN_PASS: str = ""
_DPAPI_FILE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "IOSDashboard" / "mac_kc.dpapi"


def _dpapi_protect(data: bytes) -> bytes | None:
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    in_blob = DATA_BLOB(len(data), buf)
    out_blob = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(in_blob), "IOSDashboard", None, None, None, 0x1, ctypes.byref(out_blob)):
        return None
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(blob: bytes) -> bytes | None:
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(blob, len(blob))
    in_blob = DATA_BLOB(len(blob), buf)
    out_blob = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0x1, ctypes.byref(out_blob)):
        return None
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def _get_keychain_pass() -> str:
    global _MEM_KEYCHAIN_PASS
    if _MEM_KEYCHAIN_PASS:
        return _MEM_KEYCHAIN_PASS
    env_pw = os.environ.get("MAC_KEYCHAIN_PASS") or ""
    if env_pw:
        return env_pw
    if os.name == "nt" and _DPAPI_FILE.is_file():
        try:
            raw = _dpapi_unprotect(_DPAPI_FILE.read_bytes())
            if raw:
                _MEM_KEYCHAIN_PASS = raw.decode("utf-8")
                return _MEM_KEYCHAIN_PASS
        except Exception:
            pass
    return ""


def set_mem_keychain_pass(pw: str) -> bool:
    global _MEM_KEYCHAIN_PASS
    _MEM_KEYCHAIN_PASS = pw or ""
    if os.name == "nt":
        try:
            if _MEM_KEYCHAIN_PASS:
                enc = _dpapi_protect(_MEM_KEYCHAIN_PASS.encode("utf-8"))
                if enc:
                    _DPAPI_FILE.parent.mkdir(parents=True, exist_ok=True)
                    _DPAPI_FILE.write_bytes(enc)
            elif _DPAPI_FILE.exists():
                _DPAPI_FILE.unlink()
        except Exception:
            pass
    return bool(_get_keychain_pass())


def has_keychain_pass() -> bool:
    return bool(_get_keychain_pass())


def _is_mac_keychain_unlocked(mac: dict) -> tuple[bool, str]:
    """Probe Mac login.keychain-db lock state over SSH (non-interactive)."""
    cmd = _ssh_base(mac) + ["security show-keychain-info \"$HOME/Library/Keychains/login.keychain-db\" 2>&1"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=8, creationflags=CREATE_NO_WINDOW)
        if r.returncode == 0:
            return True, "unlocked"
        out = ((r.stderr or "") + " " + (r.stdout or "")).strip()
        return False, out[:140] or "locked"
    except Exception as exc:
        return False, str(exc)[:140]


def _unlock_mac_keychain(mac: dict) -> tuple[bool, str]:
    pw = _get_keychain_pass()
    if not pw:
        return False, "no_pass"
    # Send raw UTF-8 bytes without Windows CRLF so macOS never receives a trailing '\r'
    remote_sh = (
        "KC_PW=$(tr -d '\\r\\n'); "
        "KC_DB=\"$HOME/Library/Keychains/login.keychain-db\"; "
        "security unlock-keychain -p \"$KC_PW\" \"$KC_DB\" && "
        "security set-keychain-settings -t 7200 -u \"$KC_DB\" && "
        "(security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k \"$KC_PW\" \"$KC_DB\" >/dev/null 2>&1 || true)"
    )
    cmd = _ssh_base(mac) + [remote_sh]
    try:
        r = subprocess.run(cmd, input=pw.encode("utf-8"), capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
        if r.returncode == 0:
            return True, "unlocked"
        err = (r.stderr or r.stdout or b"unlock failed").decode("utf-8", errors="replace").strip()
        return False, err[:140]
    except Exception as exc:
        return False, str(exc)[:140]


def _wrap_mac_app_to_ipa(mac: dict, out_mac_shell: str, platform: str, proj_name: str, mac_up: str = "", config: str = "Development") -> tuple[bool, str]:
    # Wrap validly signed .app into .ipa on Mac (supports Development and Shipping/Test app names).
    app_stem = proj_name if config == "Development" else f"{proj_name}-{platform}-{config}"
    wrap_cmd = (
        f"OUT_PLAT=\"{out_mac_shell}/{platform}\"; "
        f"APP=\"$OUT_PLAT/{app_stem}.app\"; "
        f"if [ ! -d \"$APP\" ]; then APP=\"$OUT_PLAT/{proj_name}.app\"; fi; "
        f"if [ ! -d \"$APP\" ]; then APP=$(find \"{out_mac_shell}\" -maxdepth 3 -name '{app_stem}.app' 2>/dev/null | head -n 1); fi; "
        f"if [ ! -d \"$APP\" ]; then APP=$(find \"{out_mac_shell}\" -maxdepth 3 -name '{proj_name}.app' 2>/dev/null | head -n 1); fi; "
        f"if [ -n \"$APP\" ] && [ -d \"$APP\" ] && ! codesign --verify --deep --strict \"$APP\" >/dev/null 2>&1; then "
        f"  UP={json.dumps(mac_up)}; "
        f"  if [ -z \"$UP\" ] || [ ! -f \"$UP\" ]; then UP=$(find \"$HOME/UE5\" \"$HOME/Project\" \"$HOME/UnrealEngine\" -maxdepth 3 -name '{proj_name}.uproject' 2>/dev/null | head -n 1); fi; "
        f"  STAGED=\"\"; "
        f"  if [ -n \"$UP\" ]; then "
        f"    STAGED=\"$(dirname \"$UP\")/Saved/StagedBuilds/{platform}/{app_stem}.app\"; "
        f"    if [ ! -d \"$STAGED\" ]; then STAGED=\"$(dirname \"$UP\")/Saved/StagedBuilds/{platform}/{proj_name}.app\"; fi; "
        f"  fi; "
        f"  if [ -n \"$STAGED\" ] && [ -d \"$STAGED\" ] && codesign --verify --deep --strict \"$STAGED\" >/dev/null 2>&1; then "
        f"    echo \"INFO: Archived app unsigned -> fallback to signed $STAGED\"; "
        f"    APP=\"$STAGED\"; "
        f"  else "
        f"    echo 'UNSIGNED_APP'; exit 0; "
        f"  fi; "
        f"fi; "
        f"if [ -z \"$APP\" ] || [ ! -d \"$APP\" ]; then echo 'NO_APP'; exit 0; fi; "
        f"mkdir -p \"$OUT_PLAT\"; "
        f"TMP=$(mktemp -d /tmp/ipa_wrap_XXXXXX); "
        f"mkdir -p \"$TMP/Payload\"; "
        f"cp -R \"$APP\" \"$TMP/Payload/\"; "
        f"IPA=\"$OUT_PLAT/{app_stem}.ipa\"; "
        f"rm -f \"$IPA\"; "
        f"(cd \"$TMP\" && zip -qry \"$IPA\" Payload); "
        f"rm -rf \"$TMP\"; "
        f"echo \"IPA_OK:$IPA\""
    )
    try:
        r = subprocess.run(_ssh_base(mac) + [wrap_cmd], capture_output=True, text=True, timeout=180, creationflags=CREATE_NO_WINDOW)
        out = (r.stdout or "").strip()
        for ln in out.splitlines():
            if ln.startswith("IPA_OK:"):
                return True, ln[7:].strip()
        return False, (out or r.stderr or "wrap skipped").strip()[:160]
    except Exception as exc:
        return False, str(exc)[:160]


class BuildRunner:
    STEPS = ["Pre-Flight", "Rsync", "Compile", "Cook", "Package", "Pull"]

    def __init__(self):
        self.lock = threading.Lock()
        self.cv = threading.Condition(self.lock)
        self.running = False
        self.attached = False
        self._attached_host = ""
        self.stop_requested = False
        self.proc: subprocess.Popen | None = None
        self.profile: dict | None = None
        self.step_states = ["Idle"] * 6
        self.percent = 0
        self.current_step = "Idle"
        self.action = "package"
        self.logs: list[dict] = []
        self.events: list[dict] = []
        self._log_seq = 0
        self._evt_seq = 0
        self._last_probe = 0.0
        self._last_probe_ok = False
        self._last_probe_note = "Idle"
        self._seen_remote_lines: set[str] = set()
        self.mac_disk_before: str = ""
        self.mac_disk_after: str = ""
        self.mac_disk_before_gb: float | None = None
        self.mac_disk_after_gb: float | None = None
        self.win_disk_before_gb: float | None = None
        self.win_disk_after_gb: float | None = None
        self.win_disk_drive: str = ""
        self.heal_active: bool = False
        self.heal_msg: str = ""
        self.heal_attempt: int = 0
        self.heal_max: int = 3
        self.heal_pct: int = 0
        self.heal_count: int = 0

    def _emit_log(self, lvl: str, msg: str):
        with self.cv:
            self._log_seq += 1
            self.logs.append({"seq": self._log_seq, "lvl": lvl, "msg": msg, "ts": time.strftime("%H:%M:%S")})
            if len(self.logs) > 2000:
                self.logs = self.logs[-1500:]
            if lvl == "ERROR":
                self._evt_seq += 1
                self.events.append({"seq": self._evt_seq, "type": "ERROR", "step": self.current_step, "msg": msg})
                self.cv.notify_all()

    def _emit_event(self, ev_type: str, msg: str):
        with self.cv:
            self._evt_seq += 1
            self.events.append({"seq": self._evt_seq, "type": ev_type, "step": self.current_step, "msg": msg})
            self.cv.notify_all()

    def status(self) -> dict:
        with self.lock:
            return {
                "running": self.running,
                "attached": self.attached,
                "profile": self.profile.get("id") if self.profile else None,
                "current_step": self.current_step,
                "action": self.action,
                "percent": self.percent,
                "steps": [{"name": n, "state": s} for n, s in zip(self.STEPS, self.step_states)],
                "log_seq": self._log_seq,
                "event_seq": self._evt_seq,
                "mac_disk_before": self.mac_disk_before,
                "mac_disk_after": self.mac_disk_after,
                "mac_disk_before_gb": self.mac_disk_before_gb,
                "mac_disk_after_gb": self.mac_disk_after_gb,
                "win_disk_before_gb": self.win_disk_before_gb,
                "win_disk_after_gb": self.win_disk_after_gb,
                "win_disk_drive": self.win_disk_drive,
                "probe_ok": self._last_probe_ok,
                "probe_note": self._last_probe_note,
                "heal_active": self.heal_active,
                "heal_msg": self.heal_msg,
                "heal_attempt": self.heal_attempt,
                "heal_max": self.heal_max,
                "heal_pct": self.heal_pct,
                "heal_count": self.heal_count,
            }

    def _detect_local_win_build(self) -> tuple[bool, int, str, str, int]:
        if os.name != "nt":
            return False, 0, "", "", 0
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.Name -notmatch '^(powershell|pwsh|cmd|conhost|python|pyinstaller|IOSDashboard)' -and $_.CommandLine -match 'AutomationTool\\.dll|UnrealBuildTool\\.dll|UnrealEditor-Cmd|RunUAT\\.bat' } | Select-Object -ExpandProperty CommandLine"],
                capture_output=True,
                text=True,
                timeout=6,
                creationflags=CREATE_NO_WINDOW,
            )
            low = (r.stdout or "").lower()
            if not low.strip():
                return False, 0, "", "", 0
            if "unrealeditor-cmd" in low or "-run=cook" in low:
                idx, step_name = 3, "Cook (Windows)"
            elif "automationtool.dll" in low or "runuat.bat" in low:
                idx, step_name = 2, "Build/UAT (Windows)"
            else:
                idx, step_name = 2, "Compile (Windows)"
            # Find newest UE log on Windows (prefer UBA/AutomationTool Saved/Logs)
            cand_dirs = [
                Path(os.environ.get("APPDATA", "")) / "Unreal Engine" / "AutomationTool" / "Logs",
            ]
            for prof in list_profiles():
                up = Path(prof.get("uproject", ""))
                if up.parent.exists():
                    cand_dirs.append(up.parent / "Saved" / "Logs")
                    eng_logs = up.parent.parent / "Engine" / "Programs" / "AutomationTool" / "Saved" / "Logs"
                    if eng_logs.exists():
                        cand_dirs.append(eng_logs)
                we = prof.get("win_engine_root", "")
                if we:
                    eng_logs = Path(we) / "Engine" / "Programs" / "AutomationTool" / "Saved" / "Logs"
                    if eng_logs.exists():
                        cand_dirs.append(eng_logs)
            newest_fp = None
            newest_mt = 0.0
            for d in cand_dirs:
                if not d.exists():
                    continue
                for pat in ("*.txt", "*.log"):
                    for f in d.glob(pat):
                        mt = f.stat().st_mtime
                        if mt > newest_mt:
                            newest_mt, newest_fp = mt, f
            # Ignore stale logs older than 3 minutes so old finished builds are never replayed as live
            if newest_fp and (time.time() - newest_mt) > 180:
                newest_fp = None
            real_pct = 50 if idx == 2 else 75
            if newest_fp and newest_fp.exists():
                try:
                    tail_txt = newest_fp.read_text(encoding="utf-8", errors="replace")[-4000:]
                    matches = re.findall(r"\[(\d+)/(\d+)\]", tail_txt)
                    if matches:
                        cur_a, tot_a = int(matches[-1][0]), int(matches[-1][1])
                        if tot_a > 0:
                            real_pct = max(5, min(95, int((cur_a / tot_a) * 100)))
                            step_name = f"Compile [{cur_a}/{tot_a}] (Windows)"
                except Exception:
                    pass
            return True, idx, step_name, (str(newest_fp) if newest_fp else ""), real_pct
        except Exception:
            return False, 0, "", "", 0

    def check_remote_active(self, mac: dict | None = None) -> None:
        now = time.monotonic()
        with self.lock:
            if self.running and not self.attached:
                return
            if now - self._last_probe < 3.0:
                return
            self._last_probe = now

        # 1) Check local Windows UE build/cook/package first
        win_ok, win_idx, win_step, win_log, win_pct = self._detect_local_win_build()
        if win_ok:
            was_attached = self.attached
            with self.lock:
                self.running = True
                self.attached = True
                self._attached_host = "Windows"
                self.current_step = win_step
                self.percent = win_pct
                self._last_probe_ok = True
                self._last_probe_note = f"Windows aktif: {win_step}"
                for i in range(6):
                    self.step_states[i] = "Done" if i < win_idx else ("Running" if i == win_idx else "Pending")
            if not was_attached:
                self._emit_log("INFO", f"Auto-detect: proses {win_step} aktif di Windows. Melampirkan log...")
            if win_log and Path(win_log).exists():
                try:
                    lines = Path(win_log).read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
                    for ln in lines:
                        s = ln.strip()
                        if s and s not in self._seen_remote_lines:
                            self._seen_remote_lines.add(s)
                            self._emit_log(classify_log_line(s), s)
                except Exception:
                    pass
            return
        elif self.attached and self._attached_host == "Windows":
            w_after = windows_storage(self.profile.get("uproject", "") if self.profile else "")
            saw_ok = any(("exitcode=0" in l.lower() or "build successful" in l.lower()) for l in self._seen_remote_lines)
            with self.lock:
                self.running = False
                self.attached = False
                self._attached_host = ""
                if saw_ok:
                    self.current_step = "Selesai (Windows)"
                    self.percent = 100
                    self.step_states = ["Done"] * 6
                    self._last_probe_ok = True
                    self._last_probe_note = "Selesai (Windows)"
                else:
                    self.current_step = "Idle"
                    self.percent = 0
                    self.step_states = ["Idle"] * 6
                    self._last_probe_note = "Idle"
                if w_after.get("ok"):
                    self.win_disk_after_gb = w_after["avail_gb"]
                    self.win_disk_drive = w_after["drive"]
            self._emit_log("SUCCESS", "Build / Package Windows selesai (100%).")
            if w_after.get("ok"):
                self._emit_log("INFO", f"Windows Storage After: {w_after['summary']}")
            self._emit_event("FINISHED", "Build / Package Windows selesai")
            return

        # 2) Check remote Mac build/cook/package (strict executable match, ignore bash -c / tail / grep)
        mac = mac or load_mac_config()
        probe_cmd = (
            "ps -ax -o comm=,args= | grep -vE 'grep|tail -|bash -c|sh -c' | "
            "grep -E '(/|^)(RunUAT|UnrealBuildTool|UnrealEditor-Cmd|xcodebuild|rsync|clang)(\\s|$)|UnrealEditor-Cmd|UnrealBuildTool\\.dll|RunUAT\\.sh' | head -n 5"
        )
        try:
            r = subprocess.run(
                _ssh_base(mac) + [probe_cmd],
                capture_output=True,
                text=True,
                timeout=6,
                creationflags=CREATE_NO_WINDOW,
            )
            if r.returncode != 0 and not (r.stdout or "").strip():
                err = (r.stderr or "").strip()
                with self.lock:
                    self._last_probe_ok = False
                    self._last_probe_note = f"SSH Mac error: {err[:80]}" if err else "Idle (tidak ada proses Mac)"
                return
            procs = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
            with self.lock:
                self._last_probe_ok = True
                self._last_probe_note = f"Mac aktif ({len(procs)} proses)" if procs else "Idle (Mac terhubung)"
            if procs:
                joined = " ".join(procs).lower()
                if "rsync" in joined:
                    idx, step_name, pct = 1, "Rsync", 25
                elif "cook" in joined or "unrealeditor" in joined:
                    idx, step_name, pct = 3, "Cook", 70
                elif "xcodebuild" in joined or "package" in joined or "archive" in joined:
                    idx, step_name, pct = 4, "Package", 90
                else:
                    plat = "TVOS" if "tvos" in joined else ("IOS" if "iphoneos" in joined else "Mac")
                    idx, step_name, pct = 2, f"Compile ({plat})", 50
                was_attached = self.attached
                with self.lock:
                    self.running = True
                    self.attached = True
                    self._attached_host = "Mac"
                    self.current_step = f"{step_name} (Auto-Detected)"
                    self.percent = pct
                    for i in range(6):
                        self.step_states[i] = "Done" if i < idx else ("Running" if i == idx else "Pending")
                if not was_attached:
                    self._emit_log("INFO", f"Auto-detect: build aktif ditemukan di Mac ({step_name}).")
                for ln in procs:
                    m = re.search(r"([A-Za-z0-9_.-]+\.(?:cpp|mm|m|c))\b", ln)
                    if m:
                        msg = f"Compiling: {m.group(1)}"
                        if msg not in self._seen_remote_lines:
                            self._seen_remote_lines.add(msg)
                            self._emit_log("INFO", msg)
            elif self.attached:
                st_after = mac_storage(mac)
                saw_ok = any(("exitcode=0" in l.lower() or "build successful" in l.lower()) for l in self._seen_remote_lines)
                with self.lock:
                    self.running = False
                    self.attached = False
                    if saw_ok:
                        self.current_step = "Selesai (Auto-Detected)"
                        self.percent = 100
                        self.step_states = ["Done"] * 6
                    else:
                        self.current_step = "Idle"
                        self.percent = 0
                        self.step_states = ["Idle"] * 6
                    if st_after.get("ok"):
                        self.mac_disk_after_gb = st_after["avail_gb"]
                        self.mac_disk_after = st_after["summary"]
                if saw_ok:
                    self._emit_log("SUCCESS", "Build remote di Mac selesai.")
                else:
                    self._emit_log("INFO", "Proses remote Mac berhenti tanpa status selesai.")
                if st_after.get("ok"):
                    self._emit_log("INFO", f"Mac Storage After: {st_after['summary']}")
                self._emit_event("FINISHED", "Build remote di Mac selesai")
        except Exception as exc:
            with self.lock:
                self._last_probe_ok = False
                self._last_probe_note = f"Probe error: {str(exc)[:80]}"

    def get_logs(self, since: int = 0) -> list[dict]:
        with self.lock:
            return [x for x in self.logs if x["seq"] > since]

    def wait_event(self, since_seq: int = 0, timeout: float = 30.0) -> dict | None:
        with self.cv:
            end = time.monotonic() + timeout
            while True:
                for ev in self.events:
                    if ev["seq"] > since_seq:
                        return ev
                if not self.running and since_seq >= self._evt_seq:
                    return None
                rem = end - time.monotonic()
                if rem <= 0:
                    return {"seq": self._evt_seq, "type": "TIMEOUT", "step": self.current_step, "msg": "No new event"}
                self.cv.wait(timeout=rem)

    def stop(self):
        was_attached = False
        with self.lock:
            self.stop_requested = True
            was_attached = self.attached
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.terminate()
                except Exception:
                    pass
        if was_attached:
            mac = load_mac_config()
            def _kill_remote():
                try:
                    kill_cmd = (
                        "pkill -9 -f UnrealEditor-Cmd 2>/dev/null; "
                        "pkill -9 -f RunUAT 2>/dev/null; "
                        "pkill -9 -f UnrealBuildTool 2>/dev/null; "
                        "pkill -9 -f xcodebuild 2>/dev/null; "
                        "echo DONE"
                    )
                    r = subprocess.run(
                        _ssh_base(mac) + [kill_cmd],
                        capture_output=True, text=True, timeout=10, creationflags=CREATE_NO_WINDOW
                    )
                    with self.lock:
                        self.running = False
                        self.attached = False
                        self.current_step = "Stopped"
                    self._emit_log("WARN", "Proses remote Mac dihentikan (SIGKILL)." if r.returncode == 0 else f"Stop remote: {r.stderr.strip()}")
                except Exception as exc:
                    self._emit_log("ERROR", f"Stop remote gagal: {exc}")
            threading.Thread(target=_kill_remote, daemon=True).start()

    def start(self, profile: dict, mac: dict | None = None, dry_run: bool = False) -> bool:
        with self.lock:
            if self.running:
                return False
            self.running = True
            self.stop_requested = False
            self.profile = profile
            self.step_states = ["Pending"] * 6
            self.percent = 0
            self.current_step = "Pre-Flight"
        threading.Thread(target=self._run_worker, args=(profile, mac or load_mac_config(), dry_run), daemon=True).start()
        return True

    def _set_step(self, idx: int, state: str, pct: int):
        with self.lock:
            self.step_states[idx] = state
            self.current_step = self.STEPS[idx]
            self.percent = pct

    def _run_worker(self, prof: dict, mac: dict, dry_run: bool):
        try:
            # 1. Pre-Flight + Capture Before Storage (Windows + Mac)
            self._set_step(0, "Running", 5)
            self._emit_log("INFO", f"Pre-Flight: {prof['name']} ({prof.get('platform','IOS')} {prof.get('config','Development')})")
            w_before = windows_storage(prof.get("uproject", ""))
            if w_before.get("ok"):
                self.win_disk_before_gb = w_before["avail_gb"]
                self.win_disk_drive = w_before["drive"]
                self._emit_log("INFO", f"Storage Before [Windows]: {w_before['summary']}")
            if not dry_run:
                m_before = mac_storage(mac)
                if m_before.get("ok"):
                    self.mac_disk_before_gb = m_before["avail_gb"]
                    self.mac_disk_before = m_before["summary"]
                    self._emit_log("INFO", f"Storage Before [Mac]: {m_before['summary']}")
                doc = mac_doctor(mac)
                if not doc.get("ok"):
                    self._set_step(0, "Error", 5)
                    self._emit_log("ERROR", f"Mac Doctor gagal: {doc.get('error')}")
                    self._emit_event("FAILED", f"Pre-Flight gagal: {doc.get('error')}")
                    return
                self._emit_log("SUCCESS", f"Mac OK: {doc.get('hostname')} | {doc.get('disk', '')}")
            self._set_step(0, "Done", 15)
            self._emit_event("STEP_DONE", "Pre-Flight selesai")

            # 2. Execute real build command (never fake 100%)
            uproject = prof.get("uproject", "")
            platform = prof.get("platform", "IOS")
            config = prof.get("config", "Development")
            action = str(prof.get("action") or "package").lower()
            self.action = action
            out_win = prof.get("artifact_out") or str(BASE_DIR / "artifacts" / prof["name"])
            out_mac = (prof.get("mac_output_dir") or "~/UE5/Builds").strip()
            if out_mac == "~":
                out_mac_shell = "$HOME"
            elif out_mac.startswith("~/"):
                out_mac_shell = "$HOME/" + out_mac[2:]
            else:
                out_mac_shell = out_mac
            if action == "cook":
                win_flags = ["-cook"]
                mac_flags = "-cook -SkipZenStore"
                self._emit_log("INFO", "Mode: Cook Only (-SkipZenStore; auto Xcode 15.4 jika tersedia untuk iOS)")
            elif action == "engine":
                win_flags = ["-build"]
                mac_flags = "-build"
                self._emit_log("INFO", "Mode: Build Engine / Target Only")
            else:
                win_cook_dir = Path(uproject).parent / "Saved" / "Cooked" / "Windows" if uproject else None
                has_win_cook = bool(win_cook_dir and win_cook_dir.is_dir() and any(win_cook_dir.iterdir()))
                cook_flag_w = "-skipcook" if (platform == "Win64" and has_win_cook) else "-cook"
                if platform == "Win64" and has_win_cook:
                    self._emit_log("INFO", "[Auto-Resume] Saved/Cooked/Windows ditemukan -> otomatis pakai -skipcook.")
                win_flags = ["-build", cook_flag_w, "-stage", "-pak", "-compressed", "-package", "-archive", f"-archivedirectory={out_win}"]
                mac_flags = f'-build -cook -SkipZenStore -stage -pak -compressed -package -archive -archivedirectory="{out_mac_shell}"'
                self._emit_log("INFO", "Mode: Full Package Game (-pak standalone)")

            if dry_run:
                for idx, name, pct, ok_msg in [
                    (1, "Rsync", 30, "Dry-run Rsync selesai."),
                    (2, "Compile", 55, "Dry-run Compile selesai."),
                    (3, "Cook", 80, "Dry-run Cook selesai."),
                    (4, "Package", 95, "Dry-run Package selesai."),
                    (5, "Pull", 100, "Dry-run Pull selesai."),
                ]:
                    if self.stop_requested:
                        self._set_step(idx, "Error", pct)
                        return
                    self._set_step(idx, "Running", max(pct - 10, 0))
                    time.sleep(0.35)
                    self._set_step(idx, "Done", pct)
                    self._emit_log("SUCCESS", ok_msg)
                self._emit_event("FINISHED", f"Dry-run {prof['name']} selesai")
                return

            if not uproject or not Path(uproject).exists():
                self._set_step(1, "Error", 15)
                self._emit_log("ERROR", f".uproject tidak ditemukan di Windows: {uproject}")
                self._emit_event("FAILED", ".uproject tidak ditemukan")
                return

            if platform == "Win64":
                eng_ver = str(prof.get("engine", "UE 5.8")).replace("UE ", "").strip()
                up_dir = Path(uproject).parent
                uat_cand = [
                    Path(prof.get("win_engine_root", "")) / "Engine" / "Build" / "BatchFiles" / "RunUAT.bat" if prof.get("win_engine_root") else None,
                    up_dir.parent / "Engine" / "Build" / "BatchFiles" / "RunUAT.bat",
                    Path(f"C:/Program Files/Epic Games/UE_{eng_ver}/Engine/Build/BatchFiles/RunUAT.bat"),
                    Path(f"D:/Epic Games/UE_{eng_ver}/Engine/Build/BatchFiles/RunUAT.bat"),
                    Path(f"D:/UE_{eng_ver}/Engine/Build/BatchFiles/RunUAT.bat"),
                ]
                uat_bat = next((p for p in uat_cand if p and p.is_file()), None)
                if not uat_bat:
                    self._set_step(2, "Error", 20)
                    self._emit_log("ERROR", f"RunUAT.bat tidak ditemukan untuk UE {eng_ver}. Set 'win_engine_root' di profile.")
                    self._emit_event("FAILED", "RunUAT.bat tidak ditemukan")
                    return
                cmd = [
                    str(uat_bat), "BuildCookRun",
                    f"-project={uproject}", "-platform=Win64", f"-clientconfig={config}",
                    *win_flags,
                    "-unattended", "-utf8output",
                ]
                self._set_step(1, "Done", 20)
                self._set_step(2, "Running", 35)
                self._emit_log("INFO", f"Menjalankan: {' '.join(cmd)}")
            elif action == "engine" and platform in ("IOS", "TVOS", "VisionOS"):
                proj_name = prof["name"]
                up_dir = Path(uproject).parent
                win_eng_root = Path(prof.get("win_engine_root") or up_dir.parent)
                build_bat = win_eng_root / "Engine" / "Build" / "BatchFiles" / "Build.bat"
                if not build_bat.is_file():
                    self._set_step(2, "Error", 20)
                    self._emit_log("ERROR", f"Build.bat tidak ditemukan: {build_bat}")
                    self._emit_event("FAILED", "Build.bat tidak ditemukan")
                    return
                cmd = [
                    str(build_bat), proj_name, platform, config,
                    f"-Project={uproject}", "-Progress", "-NoHotReloadFromIDE",
                ]
                self._set_step(1, "Running", 20)
                self._set_step(2, "Running", 35)
                self._emit_log("INFO", f"[Modular] Windows→Mac Remote Compile ({platform} {config}): {' '.join(cmd)}")
            else:
                proj_name = prof["name"]
                cfg_eng = prof.get("mac_engine_root") or mac.get("mac_engine_root", "")
                cfg_up = prof.get("mac_uproject") or ""
                # Modular sync: ensure common UAT/UBT files & folders excluded by partial Windows->Mac rsync are present.
                win_eng_root = Path(prof.get("win_engine_root") or Path(uproject).parent.parent)
                sync_files = [
                    "Engine/Binaries/DotNET/EpicGames.Perforce.Native/win-x64/Release/EpicGames.Perforce.Native.dll",
                    "Engine/Binaries/DotNET/EpicGames.Perforce.Native/mac-x64/Release/EpicGames.Perforce.Native.dylib",
                    "Engine/Binaries/DotNET/EpicGames.Perforce.Native/linux-x64/Release/EpicGames.Perforce.Native.so",
                    "Engine/Binaries/DotNET/OneSky.dll",
                ]
                sync_dirs = [
                    ("Engine/Source/Programs/AutomationTool/Linux", "Engine/Source/Programs/AutomationTool/Linux/Linux.Automation.csproj"),
                    ("Engine/Source/Programs/UnrealBuildTool.Tests", "Engine/Source/Programs/UnrealBuildTool.Tests/UnrealBuildTool.Tests.csproj"),
                ]
                check_lines = [f'[ ! -f "$UP_ROOT/{rel}" ] && echo "MISS_F:{rel}"' for rel in sync_files]
                check_lines += [f'[ ! -f "$UP_ROOT/{marker}" ] && echo "MISS_D:{d}"' for d, marker in sync_dirs]
                probe_cmd = (
                    f"UP={json.dumps(cfg_up)}; "
                    f"if [ -z \"$UP\" ] || [ ! -f \"$UP\" ]; then UP=$(find \"$HOME/UE5\" \"$HOME/Project\" \"$HOME/UnrealEngine\" -maxdepth 3 -name '{proj_name}.uproject' 2>/dev/null | head -n 1); fi; "
                    f"if [ -n \"$UP\" ] && [ -f \"$UP\" ]; then UP_ROOT=$(dirname \"$(dirname \"$UP\")\"); echo \"ROOT:$UP_ROOT\"; "
                    + "; ".join(check_lines) + "; fi"
                )
                pr_nat = subprocess.run(_ssh_base(mac) + [probe_cmd], capture_output=True, text=True, timeout=12, creationflags=CREATE_NO_WINDOW)
                mac_up_root = ""
                miss_f, miss_d = [], []
                for ln in (pr_nat.stdout or "").splitlines():
                    if ln.startswith("ROOT:"):
                        mac_up_root = ln[5:].strip()
                    elif ln.startswith("MISS_F:"):
                        miss_f.append(ln[7:].strip())
                    elif ln.startswith("MISS_D:"):
                        miss_d.append(ln[7:].strip())
                if mac_up_root and (miss_f or miss_d):
                    key = (mac.get("key_path") or "").strip()
                    scp_base = ["scp", "-P", str(mac.get("port", 22))] + (["-i", os.path.expanduser(key)] if key else [])
                    for rel in miss_f:
                        local_f = win_eng_root / Path(rel)
                        if not local_f.is_file():
                            continue
                        remote_dir = f"{mac_up_root}/{str(Path(rel).parent).replace(os.sep, '/')}"
                        subprocess.run(_ssh_base(mac) + [f'mkdir -p "{remote_dir}"'], capture_output=True, timeout=8, creationflags=CREATE_NO_WINDOW)
                        sr = subprocess.run(scp_base + [str(local_f), f"{mac['user']}@{mac['host']}:{remote_dir}/{local_f.name}"], capture_output=True, text=True, timeout=30, creationflags=CREATE_NO_WINDOW)
                        if sr.returncode == 0:
                            self._emit_log("INFO", f"Auto-sync file ke Mac: {rel}")
                        else:
                            self._emit_log("WARN", f"Gagal sync {rel}: {(sr.stderr or '').strip()[:140]}")
                    for d_rel in miss_d:
                        local_d = win_eng_root / Path(d_rel)
                        if not local_d.is_dir():
                            continue
                        remote_parent = f"{mac_up_root}/{str(Path(d_rel).parent).replace(os.sep, '/')}"
                        subprocess.run(_ssh_base(mac) + [f'mkdir -p "{remote_parent}"'], capture_output=True, timeout=8, creationflags=CREATE_NO_WINDOW)
                        sr = subprocess.run(scp_base + ["-r", str(local_d), f"{mac['user']}@{mac['host']}:{remote_parent}/"], capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW)
                        if sr.returncode == 0:
                            self._emit_log("INFO", f"Auto-sync folder ke Mac: {d_rel}")
                        else:
                            self._emit_log("WARN", f"Gagal sync folder {d_rel}: {(sr.stderr or '').strip()[:140]}")
                if action == "cook":
                    mac_dev_prefix = ""
                    if platform == "IOS":
                        mac_dev_prefix = "if [ -d /Applications/Xcode_15.4.app/Contents/Developer ]; then export DEVELOPER_DIR=/Applications/Xcode_15.4.app/Contents/Developer; echo 'INFO: [JMT-5627] Using Xcode 15.4 for iOS .metallib cook'; fi; "
                    remote_cmd = (
                        f"set -e; {mac_dev_prefix}"
                        f"UP={json.dumps(cfg_up)}; "
                        f"if [ -z \"$UP\" ] || [ ! -f \"$UP\" ]; then "
                        f"  UP=$(find \"$HOME/UE5\" \"$HOME/Project\" \"$HOME/UnrealEngine\" -maxdepth 3 -name '{proj_name}.uproject' 2>/dev/null | head -n 1); "
                        f"fi; "
                        f"if [ -z \"$UP\" ] || [ ! -f \"$UP\" ]; then echo 'ERROR: {proj_name}.uproject tidak ditemukan di Mac (cek ~/UE5, ~/Project, ~/UnrealEngine)'; exit 3; fi; "
                        f"UP_ROOT=$(dirname \"$(dirname \"$UP\")\"); "
                        f"EDITOR=\"$UP_ROOT/Engine/Binaries/Mac/UnrealEditor-Cmd\"; "
                        f"echo \"INFO: Auto-detected UP=$UP\"; "
                        f"if [ -x \"$EDITOR\" ]; then "
                        f"  echo \"INFO: Auto-detected UnrealEditor-Cmd=$EDITOR\"; "
                        f"  \"$EDITOR\" \"$UP\" -run=Cook -TargetPlatform={platform} -SkipZenStore -ddc=NoZenLocalFallback -unattended -nop4 -utf8output; "
                        f"else "
                        f"  UAT=\"$UP_ROOT/Engine/Build/BatchFiles/RunUAT.sh\"; "
                        f"  if [ ! -f \"$UAT\" ]; then echo 'ERROR: UnrealEditor-Cmd maupun RunUAT.sh tidak ditemukan di Mac'; exit 2; fi; "
                        f"  echo \"INFO: Fallback RunUAT=$UAT\"; "
                        f"  UAT_DIR=$(dirname \"$UAT\"); "
                        f"  for s in \"$UAT\" \"$UAT_DIR\"/*.sh \"$UAT_DIR\"/Mac/*.sh; do "
                        f"    [ -f \"$s\" ] || continue; "
                        f"    if LC_ALL=C grep -q $'\\r' \"$s\" 2>/dev/null; then tr -d '\\r' < \"$s\" > \"$s.tmp\" && mv \"$s.tmp\" \"$s\" && echo \"INFO: Fixed CRLF in $s\"; fi; "
                        f"    chmod +x \"$s\" 2>/dev/null || true; "
                        f"  done; "
                        f"  find \"$UP_ROOT/Engine/Source/Programs\" \"$UP_ROOT/Engine/Plugins\" -maxdepth 6 -type d -name uatobj 2>/dev/null | while IFS= read -r uo; do "
                        f"    par=$(dirname \"$uo\"); "
                        f"    if [ -d \"$par/obj\" ]; then rm -rf \"$uo\" \"$par/uatbin\" && echo \"INFO: Removed duplicate $uo\"; fi; "
                        f"  done; "
                        f"  \"$UAT\" BuildCookRun -project=\"$UP\" -platform={platform} -clientconfig={config} -cook -SkipZenStore -unattended -utf8output; "
                        f"fi"
                    )
                    self._set_step(1, "Done", 20)
                    self._set_step(3, "Running", 40)
                    self._emit_log("INFO", f"Menjalankan Cook modular via UnrealEditor-Cmd di Mac ({mac['host']})...")
                else:
                    remote_cmd = (
                        f"set -e; "
                        f"UP={json.dumps(cfg_up)}; "
                        f"if [ -z \"$UP\" ] || [ ! -f \"$UP\" ]; then "
                        f"  UP=$(find \"$HOME/UE5\" \"$HOME/Project\" \"$HOME/UnrealEngine\" -maxdepth 3 -name '{proj_name}.uproject' 2>/dev/null | head -n 1); "
                        f"fi; "
                        f"if [ -z \"$UP\" ] || [ ! -f \"$UP\" ]; then echo 'ERROR: {proj_name}.uproject tidak ditemukan di Mac (cek ~/UE5, ~/Project, ~/UnrealEngine)'; exit 3; fi; "
                        f"UP_ROOT=$(dirname \"$(dirname \"$UP\")\"); "
                        f"UAT=''; "
                        f"for cand in \"$UP_ROOT/Engine/Build/BatchFiles/RunUAT.sh\" {json.dumps(cfg_eng)}/Engine/Build/BatchFiles/RunUAT.sh \"/Users/Shared/Epic Games\"/UE_*/Engine/Build/BatchFiles/RunUAT.sh \"$HOME/UE5\"/*/Engine/Build/BatchFiles/RunUAT.sh \"$HOME/UnrealEngine/Engine/Build/BatchFiles/RunUAT.sh\"; do "
                        f"  if [ -f \"$cand\" ]; then UAT=\"$cand\"; break; fi; "
                        f"done; "
                        f"if [ -z \"$UAT\" ]; then echo 'ERROR: RunUAT.sh tidak ditemukan di Mac'; exit 2; fi; "
                        f"echo \"INFO: Auto-detected UP=$UP\"; "
                        f"echo \"INFO: Auto-detected UAT=$UAT\"; "
                        f"UAT_DIR=$(dirname \"$UAT\"); "
                        f"for s in \"$UAT\" \"$UAT_DIR\"/*.sh \"$UAT_DIR\"/Mac/*.sh; do "
                        f"  [ -f \"$s\" ] || continue; "
                        f"  if LC_ALL=C grep -q $'\\r' \"$s\" 2>/dev/null; then tr -d '\\r' < \"$s\" > \"$s.tmp\" && mv \"$s.tmp\" \"$s\" && echo \"INFO: Fixed CRLF in $s\"; fi; "
                        f"  chmod +x \"$s\" 2>/dev/null || true; "
                        f"done; "
                        f"find \"$UP_ROOT/Engine/Source/Programs\" \"$UP_ROOT/Engine/Plugins\" -maxdepth 6 -type d -name uatobj 2>/dev/null | while IFS= read -r uo; do "
                        f"  par=$(dirname \"$uo\"); "
                        f"  if [ -d \"$par/obj\" ]; then rm -rf \"$uo\" \"$par/uatbin\" && echo \"INFO: Removed duplicate $uo\"; fi; "
                        f"done; "
                        f"FLAGS={json.dumps(mac_flags)}; "
                        f"if [ {json.dumps(action)} = 'package' ] && [ -x \"$UP_ROOT/Engine/Binaries/Mac/UnrealEditor-Cmd\" ]; then "
                        f"  FLAGS=$(echo \"$FLAGS\" | sed 's/-build /-nobuild /g'); "
                        f"  echo 'INFO: [Modular] MacCook UnrealEditor-Cmd ditemukan -> auto-switching -build to -nobuild'; "
                        f"fi; "
                        f"COOK_DIR=\"$(dirname \"$UP\")/Saved/Cooked/{platform}\"; "
                        f"if [ {json.dumps(action)} = 'package' ] && [ -d \"$COOK_DIR\" ] && [ -n \"$(ls -A \"$COOK_DIR\" 2>/dev/null)\" ]; then "
                        f"  FLAGS=$(echo \"$FLAGS\" | sed 's/-cook /-skipcook /g'); "
                        f"  echo \"INFO: [Auto-Resume] Saved/Cooked/{platform} ditemukan di Mac -> otomatis pakai -skipcook\"; "
                        f"fi; "
                        f"\"$UAT\" BuildCookRun -project=\"$UP\" -platform={platform} -clientconfig={config} "
                        f"$FLAGS -unattended -utf8output"
                    )
                    kc_pw_for_session = ""
                    if action == "package" and has_keychain_pass():
                        kc_pw_for_session = _get_keychain_pass()
                        remote_cmd = (
                            "IFS= read -r KC_PW || true; "
                            "KC_PW=$(printf '%s' \"$KC_PW\" | tr -d '\\r\\n'); "
                            "KC_DB=\"$HOME/Library/Keychains/login.keychain-db\"; "
                            "if [ -n \"$KC_PW\" ] && security unlock-keychain -p \"$KC_PW\" \"$KC_DB\"; then "
                            "  security set-keychain-settings -t 7200 -u \"$KC_DB\" || true; "
                            "  if security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k \"$KC_PW\" \"$KC_DB\" >/dev/null 2>&1; then "
                            "    echo 'INFO: [Keychain] partition-list OK (codesign diizinkan)'; "
                            "  else "
                            "    echo 'WARN: [Keychain] set-key-partition-list gagal (cek ACL private key di Keychain Access)'; "
                            "  fi; "
                            "  echo 'INFO: [Keychain] login.keychain-db terbuka di sesi SSH Build'; "
                            "else "
                            "  echo 'WARN: [Keychain] gagal unlock login.keychain-db di sesi SSH Build'; "
                            "fi; "
                            "unset KC_PW; "
                            + remote_cmd
                        )
                        self._emit_log("INFO", "Unlock Mac login.keychain-db langsung di sesi SSH yang sama dengan Build...")
                    self._set_step(1, "Running", 20)
                    self._emit_log("INFO", f"Menjalankan RunUAT modular di Mac ({mac['host']})...")
                cmd = _ssh_base(mac) + [remote_cmd]

            self.heal_active = False
            self.heal_msg = ""
            self.heal_attempt = 0
            self.heal_pct = 0
            self.heal_count = 0
            healed_paths: set[str] = set()
            mac_root_for_heal = ""
            if platform != "Win64":
                mac_root_for_heal = locals().get("mac_up_root", "") or ""
            win_root_for_heal = Path(prof.get("win_engine_root") or Path(uproject).parent.parent)
            kc_stdin_pw = locals().get("kc_pw_for_session", "") or ""

            rc = 1
            max_attempts = 4 if (platform != "Win64" and action != "engine") else 1
            self.heal_max = max_attempts - 1
            for attempt in range(max_attempts):
                attempt_lines: list[str] = []
                self.proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE if kc_stdin_pw else None,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=CREATE_NO_WINDOW,
                )
                if kc_stdin_pw and self.proc.stdin is not None:
                    try:
                        self.proc.stdin.write(kc_stdin_pw + "\n")
                        self.proc.stdin.flush()
                    except Exception:
                        pass
                    finally:
                        try:
                            self.proc.stdin.close()
                        except Exception:
                            pass
                assert self.proc.stdout is not None
                for raw_ln in self.proc.stdout:
                    if self.stop_requested:
                        self.proc.terminate()
                        self._emit_log("WARN", "Build dihentikan oleh user.")
                        self._emit_event("STOPPED", "Build dihentikan")
                        return
                    ln = raw_ln.strip()
                    if not ln:
                        continue
                    attempt_lines.append(ln)
                    if ln.startswith("INFO: Auto-detected UP="):
                        up_val = ln.split("=", 1)[1].strip()
                        if "/" in up_val:
                            mac_root_for_heal = str(Path(up_val).parent.parent).replace("\\", "/")
                    low = ln.lower()
                    if "compiling" in low or "unrealbuildtool" in low:
                        self._set_step(2, "Running", 45)
                    elif "cook command" in low or "cooking" in low or "logcook:" in low:
                        self._set_step(2, "Done", 55)
                        self._set_step(3, "Running", 65)
                    elif "[auto-resume]" in low and "-skipcook" in low:
                        self._set_step(3, "Done", max(self.percent, 70))
                    elif "stage" in low or "package" in low or "archive" in low:
                        self._set_step(1, "Done", max(self.percent, 72))
                        self._set_step(2, "Done", max(self.percent, 75))
                        self._set_step(3, "Done", 78)
                        self._set_step(4, "Running", 85)
                    self._emit_log(classify_log_line(ln), ln)

                rc = self.proc.wait()
                if rc == 0 or platform == "Win64" or attempt >= max_attempts - 1 or not mac_root_for_heal:
                    self.heal_active = False
                    break

                # Generic self-healing: parse missing Engine/... paths from Mac error log, scp from Windows, and retry automatically.
                missing = [r for r in _extract_missing_engine_paths(attempt_lines, mac_root_for_heal) if r not in healed_paths]
                if not missing:
                    self.heal_active = False
                    break
                self.heal_active = True
                self.heal_attempt = attempt + 1
                self.heal_pct = 5
                self.heal_msg = f"Mendeteksi {len(missing)} item hilang di Mac — memulai auto-sync..."
                self._set_step(1, "Running", max(self.percent, 20))
                self._emit_log("WARN", f"[Auto-Heal {attempt + 1}/{self.heal_max}] {self.heal_msg}")
                synced_any = False
                key = (mac.get("key_path") or "").strip()
                scp_base = ["scp", "-P", str(mac.get("port", 22))] + (["-i", os.path.expanduser(key)] if key else [])
                for idx_m, rel in enumerate(missing):
                    healed_paths.add(rel)
                    self.heal_pct = int(((idx_m + 1) / max(len(missing), 1)) * 95)
                    self.heal_msg = f"Sync ({idx_m + 1}/{len(missing)}): {rel}"
                    local_p = win_root_for_heal / Path(rel)
                    if local_p.is_dir():
                        remote_parent = f"{mac_root_for_heal}/{str(Path(rel).parent).replace(os.sep, '/')}"
                        subprocess.run(_ssh_base(mac) + [f'mkdir -p "{remote_parent}"'], capture_output=True, timeout=8, creationflags=CREATE_NO_WINDOW)
                        sr = subprocess.run(scp_base + ["-r", str(local_p), f"{mac['user']}@{mac['host']}:{remote_parent}/"], capture_output=True, text=True, timeout=90, creationflags=CREATE_NO_WINDOW)
                        if sr.returncode == 0:
                            synced_any = True
                            self.heal_count += 1
                            self._emit_log("INFO", f"[Auto-Heal] Sync folder hilang ke Mac: {rel}")
                        else:
                            self._emit_log("WARN", f"[Auto-Heal] Gagal sync folder {rel}: {(sr.stderr or '').strip()[:120]}")
                    elif rel.lower().endswith(".csproj") and local_p.parent.is_dir():
                        dir_rel = str(Path(rel).parent).replace("\\", "/")
                        if dir_rel in healed_paths:
                            continue
                        healed_paths.add(dir_rel)
                        remote_parent = f"{mac_root_for_heal}/{str(Path(dir_rel).parent).replace(os.sep, '/')}"
                        subprocess.run(_ssh_base(mac) + [f'mkdir -p "{remote_parent}"'], capture_output=True, timeout=8, creationflags=CREATE_NO_WINDOW)
                        sr = subprocess.run(scp_base + ["-r", str(local_p.parent), f"{mac['user']}@{mac['host']}:{remote_parent}/"], capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW)
                        if sr.returncode == 0:
                            synced_any = True
                            self.heal_count += 1
                            self._emit_log("INFO", f"[Auto-Heal] Sync folder hilang ke Mac: {dir_rel}")
                        else:
                            self._emit_log("WARN", f"[Auto-Heal] Gagal sync folder {dir_rel}: {(sr.stderr or '').strip()[:120]}")
                    elif local_p.is_file():
                        remote_dir = f"{mac_root_for_heal}/{str(Path(rel).parent).replace(os.sep, '/')}"
                        subprocess.run(_ssh_base(mac) + [f'mkdir -p "{remote_dir}"'], capture_output=True, timeout=8, creationflags=CREATE_NO_WINDOW)
                        sr = subprocess.run(scp_base + [str(local_p), f"{mac['user']}@{mac['host']}:{remote_dir}/{local_p.name}"], capture_output=True, text=True, timeout=45, creationflags=CREATE_NO_WINDOW)
                        if sr.returncode == 0:
                            synced_any = True
                            self.heal_count += 1
                            self._emit_log("INFO", f"[Auto-Heal] Sync file hilang ke Mac: {rel}")
                        else:
                            self._emit_log("WARN", f"[Auto-Heal] Gagal sync file {rel}: {(sr.stderr or '').strip()[:120]}")
                if not synced_any:
                    self.heal_active = False
                    break
                self.heal_pct = 100
                self.heal_msg = f"Selesai sync {self.heal_count} item — retry build ({attempt + 1}/{self.heal_max})..."
                self._emit_log("INFO", f"[Auto-Heal] {self.heal_msg}")
            self.heal_active = False

            if rc != 0:
                self._set_step(4, "Error", self.percent)
                if rc == 103 and action == "package" and platform != "Win64":
                    tgt = prof["name"] if config == "Development" else f"{prof['name']}-{platform}-{config}"
                    self._emit_log("ERROR", f"Target {tgt}.target belum ada di Mac (ExitCode=103). Jalankan 'Build Engine / Target' ({config}) dulu sebelum Package.")
                    self._emit_event("FAILED", f"Missing {tgt}.target — jalankan Build Engine ({config}) dulu")
                else:
                    self._emit_log("ERROR", f"Build gagal dengan exit code {rc}.")
                    self._emit_event("FAILED", f"Exit code {rc}")
                return

            if action == "engine" and platform in ("IOS", "TVOS", "VisionOS"):
                proj_name = prof["name"]
                cfg_up = prof.get("mac_uproject") or ""
                win_up_path = Path(uproject)
                win_drive = win_up_path.drive.replace(":", "")
                win_rel = str(win_up_path.parent).replace("\\", "/")
                if ":" in win_rel:
                    win_rel = win_rel.split(":", 1)[1].lstrip("/")
                pc_name = os.environ.get("COMPUTERNAME", "")
                tgt_base = proj_name if config == "Development" else f"{proj_name}-{platform}-{config}"
                sync_bin_cmd = (
                    f"DST_UP={json.dumps(cfg_up)}; "
                    f"if [ -z \"$DST_UP\" ] || [ ! -f \"$DST_UP\" ]; then DST_UP=$(find \"$HOME/UE5\" \"$HOME/Project\" \"$HOME/UnrealEngine\" -maxdepth 3 -name '{proj_name}.uproject' 2>/dev/null | head -n 1); fi; "
                    f"SRC_DIR=\"$HOME/UE5/Builds/{pc_name}/{win_drive}/{win_rel}/Binaries/{platform}\"; "
                    f"if [ -n \"$DST_UP\" ] && [ -d \"$SRC_DIR\" ]; then "
                    f"  DST_DIR=\"$(dirname \"$DST_UP\")/Binaries/{platform}\"; "
                    f"  if [ \"$SRC_DIR\" != \"$DST_DIR\" ] && [ -f \"$SRC_DIR/{tgt_base}\" ]; then "
                    f"    mkdir -p \"$DST_DIR\" && cp -f \"$SRC_DIR/{tgt_base}\" \"$SRC_DIR/{tgt_base}.stub\" \"$SRC_DIR/{tgt_base}.target\" \"$DST_DIR/\" 2>/dev/null || cp -f \"$SRC_DIR/{tgt_base}\" \"$DST_DIR/\"; "
                    f"    echo \"SYNC_OK:$DST_DIR\"; "
                    f"  else echo 'SYNC_SKIP'; fi; "
                    f"else echo \"SYNC_MISS:$SRC_DIR\"; fi"
                )
                sr_bin = subprocess.run(_ssh_base(mac) + [sync_bin_cmd], capture_output=True, text=True, timeout=30, creationflags=CREATE_NO_WINDOW)
                out_bin = (sr_bin.stdout or "").strip()
                if "SYNC_OK:" in out_bin:
                    self._emit_log("SUCCESS", f"[Modular] Auto-sync binary {platform} terbaru ke folder Package Mac selesai.")
                elif "SYNC_MISS:" in out_bin:
                    self._emit_log("WARN", f"[Modular] Folder remote binary tidak ditemukan untuk auto-sync: {out_bin}")

            codesign_failed = any(("errsecinternalcomponent" in l.lower() or "command codesign failed" in l.lower()) for l in attempt_lines)
            if codesign_failed and platform != "Win64" and action == "package":
                self._set_step(4, "Error", self.percent)
                self._emit_log("ERROR", "CodeSign gagal (errSecInternalComponent): login.keychain-db Mac terkunci. Isi 'Mac Keychain Password' di Setup Mac (Modular) lalu ulangi Package.")
                self._emit_event("FAILED", "CodeSign gagal — Mac keychain terkunci")
                return
            self._set_step(1, "Done", max(self.percent, 88))
            self._set_step(2, "Done", max(self.percent, 89))
            self._set_step(3, "Done", max(self.percent, 89))
            self._set_step(4, "Done", 90)
            if platform != "Win64" and action == "package" and out_win:
                self._set_step(5, "Running", 93)
                ok_ipa, ipa_info = False, ""
                if platform in ("IOS", "TVOS", "VisionOS"):
                    app_stem = prof["name"] if config == "Development" else f"{prof['name']}-{platform}-{config}"
                    self._emit_log("INFO", f"Mengompresi & membungkus {app_stem}.app → {app_stem}.ipa di Mac (tunggu ~20-40 dtk)...")
                    ok_ipa, ipa_info = _wrap_mac_app_to_ipa(mac, out_mac_shell, platform, prof["name"], prof.get("mac_uproject") or "", config)
                    if ok_ipa:
                        self._set_step(5, "Running", 96)
                        self._emit_log("SUCCESS", f"IPA dibuat di Mac: {ipa_info}")
                    else:
                        self._emit_log("WARN", f"Wrap IPA dilewati: {ipa_info}")
                key = (mac.get("key_path") or "").strip()
                scp_cmd = ["scp", "-P", str(mac.get("port", 22))]
                if key:
                    scp_cmd.extend(["-i", os.path.expanduser(key)])
                if ok_ipa:
                    dest_dir = Path(out_win) / platform
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    ipa_name = Path(ipa_info).name if ipa_info else f"{prof['name']}.ipa"
                    dest_file = dest_dir / ipa_name
                    self._emit_log("INFO", f"Auto-Pull IPA dari Mac → Windows ({dest_file})...")
                    remote_src = f"{mac['user']}@{mac['host']}:{out_mac_shell.replace('$HOME', '~')}/{platform}/{ipa_name}"
                    scp_cmd.extend([remote_src, str(dest_file)])
                else:
                    Path(out_win).mkdir(parents=True, exist_ok=True)
                    self._emit_log("INFO", f"Auto-Pull artifact dari Mac ({out_mac}) → Windows ({out_win})...")
                    remote_src = f"{mac['user']}@{mac['host']}:{out_mac_shell.replace('$HOME', '~')}/{platform}"
                    scp_cmd.extend(["-r", remote_src, str(out_win)])
                pr = subprocess.run(
                    scp_cmd, capture_output=True, text=True, timeout=600, creationflags=CREATE_NO_WINDOW
                )
                if pr.returncode != 0:
                    self._set_step(5, "Error", 93)
                    self._emit_log("ERROR", f"Auto-Pull gagal (exit {pr.returncode}): {(pr.stderr or pr.stdout).strip()[:300]}")
                    self._emit_event("FAILED", "Auto-Pull artifact gagal")
                    return
                self._emit_log("SUCCESS", f"Artifact berhasil disalin ke Windows: {out_win}")
            self._set_step(5, "Done", 100)
            self._emit_log("SUCCESS", f"Pipeline {prof['name']} selesai 100%.")
            self._emit_event("FINISHED", f"Pipeline {prof['name']} selesai 100%")
        finally:
            try:
                w_after = windows_storage(prof.get("uproject", ""))
                if w_after.get("ok"):
                    self.win_disk_after_gb = w_after["avail_gb"]
                    if self.win_disk_before_gb is not None:
                        dw = round(self.win_disk_after_gb - self.win_disk_before_gb, 2)
                        self._emit_log("INFO", f"Storage Impact [Windows {w_after['drive']}]: {self.win_disk_before_gb} GB → {self.win_disk_after_gb} GB (Δ {dw:+} GB)")
                if not dry_run:
                    m_after = mac_storage(mac)
                    if m_after.get("ok"):
                        self.mac_disk_after_gb = m_after["avail_gb"]
                        self.mac_disk_after = m_after["summary"]
                        if self.mac_disk_before_gb is not None:
                            dm = round(self.mac_disk_after_gb - self.mac_disk_before_gb, 2)
                            self._emit_log("INFO", f"Storage Impact [Mac]: {self.mac_disk_before_gb} GB → {self.mac_disk_after_gb} GB (Δ {dm:+} GB)")
            except Exception:
                pass
            with self.cv:
                self.running = False
                self.cv.notify_all()


RUNNER = BuildRunner()
