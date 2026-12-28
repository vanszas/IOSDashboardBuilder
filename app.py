import asyncio
import collections
import ctypes
import datetime
import http.server
import io
import json
import logging
import logging.handlers
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import webview

import build_core

HOST = "127.0.0.1"
PORT = 8765

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    UI_DIR = Path(sys._MEIPASS) / "ui"
    APP_DIR = Path(sys.executable).resolve().parent
    ICON_ICO = Path(sys._MEIPASS) / "app_icon.ico"
else:
    UI_DIR = Path(__file__).resolve().parent / "ui"
    APP_DIR = Path(__file__).resolve().parent
    ICON_ICO = APP_DIR / "app_icon.ico"

LOG_FILE = APP_DIR / "iOSDebugger.log"
logger = logging.getLogger("iOSDebugger")
logger.setLevel(logging.INFO)
if not logger.handlers:
    _fh = logging.handlers.RotatingFileHandler(
        LOG_FILE, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    _fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(_fh)

LOG_BUFFER = collections.deque(maxlen=300)
LOG_LOCK = threading.Lock()
LOG_SEQ = 0
USER_APP_EXES = set()
CURRENT_APP = ""
INSTALL_STATE = {"running": False, "percent": 0, "stage": "Idle", "error": ""}


_IPA_UPLOADS = {}


def _run_ipa_install_thread(ipa_path: str, delete_after: bool = False, base_pct: int = 0):
    def _worker():
        INSTALL_STATE.update({"running": True, "percent": max(5, base_pct), "stage": "Connecting...", "error": ""})
        try:
            async def _install():
                from pymobiledevice3.lockdown import create_using_usbmux
                from pymobiledevice3.services.installation_proxy import InstallationProxyService

                def on_progress(pct: int):
                    mapped = base_pct + int((int(pct) / 100.0) * (99 - base_pct))
                    INSTALL_STATE["percent"] = max(base_pct, min(99, mapped))
                    INSTALL_STATE["stage"] = f"Installing... {INSTALL_STATE['percent']}%"

                ld = await create_using_usbmux()
                INSTALL_STATE.update({"percent": max(10, base_pct), "stage": "Installing IPA..."})
                async with InstallationProxyService(lockdown=ld) as svc:
                    await svc.install_from_local(ipa_path, handler=on_progress)

            logger.info("Installing IPA from %s", ipa_path)
            asyncio.run(_install())
            INSTALL_STATE.update({"running": False, "percent": 100, "stage": "Selesai (100%)", "error": ""})
            logger.info("IPA installed successfully")
        except Exception as exc:
            logger.exception("IPA install failed")
            INSTALL_STATE.update({"running": False, "percent": 0, "stage": "Gagal", "error": str(exc)})
        finally:
            if delete_after and os.path.exists(ipa_path):
                try:
                    os.remove(ipa_path)
                except OSError:
                    pass

    threading.Thread(target=_worker, daemon=True).start()


def _win_pick_dialog(mode: str = "file", filter_str: str = "All files (*.*)|*.*") -> str:
    """Open a TopMost native Windows file or folder dialog (thread-safe, works in Tauri/headless mode)."""
    if mode == "folder":
        code = (
            "import tkinter as tk; from tkinter import filedialog; "
            "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); r.update(); "
            "p = filedialog.askdirectory(parent=r); "
            "print(p or '', end=''); r.destroy()"
        )
    else:
        # Convert WinForms filter 'Label (*.ipa)|*.ipa|All (*.*)|*.*' -> tkinter tuples
        parts = [x.strip() for x in filter_str.split("|")]
        ftypes = [(parts[i], parts[i + 1].replace(";", " ")) for i in range(0, len(parts) - 1, 2)]
        if not ftypes:
            ftypes = [("All files", "*.*")]
        ft_repr = repr(ftypes)
        code = (
            "import tkinter as tk; from tkinter import filedialog; "
            "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); r.update(); "
            f"p = filedialog.askopenfilename(parent=r, filetypes={ft_repr}); "
            "print(p or '', end=''); r.destroy()"
        )
    py_exe = sys.executable
    if py_exe.lower().endswith("pythonw.exe"):
        cand = py_exe[:-5] + ".exe"
        if os.path.exists(cand):
            py_exe = cand
    proc = subprocess.run(
        [py_exe, "-c", code],
        capture_output=True, text=True, creationflags=0x08000000,
    )
    if proc.returncode != 0:
        logger.warning("_win_pick_dialog failed (rc=%s): %s", proc.returncode, (proc.stderr or "").strip())
    return (proc.stdout or "").strip()


def append_log(line: str) -> None:
    global LOG_SEQ, CURRENT_APP
    for exe in USER_APP_EXES:
        if f" {exe}[" in line or f" {exe}(" in line:
            CURRENT_APP = exe
            break
    with LOG_LOCK:
        LOG_SEQ += 1
        LOG_BUFFER.append((LOG_SEQ, line))


async def _get_connected_devices_async():
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.usbmux import list_devices

    devices = []
    for dev in await list_devices():
        try:
            lockdown = await create_using_usbmux(serial=dev.serial)
            devices.append(
                {
                    "udid": dev.serial,
                    "name": lockdown.display_name or "iPhone",
                    "ios_version": lockdown.product_version or "?",
                    "product_type": lockdown.product_type or "",
                }
            )
        except Exception:
            devices.append(
                {
                    "udid": dev.serial,
                    "name": "iOS Device",
                    "ios_version": "?",
                    "product_type": "",
                }
            )
    return devices


def get_connected_devices():
    return asyncio.run(_get_connected_devices_async())


async def _get_installed_apps_async():
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.installation_proxy import InstallationProxyService

    lockdown = await create_using_usbmux()
    async with InstallationProxyService(lockdown=lockdown) as svc:
        apps_dict = await svc.get_apps(application_type="User")
    result = []
    for bundle_id, info in apps_dict.items():
        name = info.get("CFBundleDisplayName") or info.get("CFBundleName") or bundle_id
        exe = info.get("CFBundleExecutable") or name
        result.append({"name": name, "bundle_id": bundle_id, "executable": exe})
    result.sort(key=lambda x: x["name"].lower())
    return result


async def _get_installed_apps_async_populate():
    apps = await _get_installed_apps_async()
    USER_APP_EXES.clear()
    for a in apps:
        if a.get("executable"):
            USER_APP_EXES.add(a["executable"])
    return apps


def get_installed_apps():
    apps = asyncio.run(_get_installed_apps_async())
    USER_APP_EXES.clear()
    for a in apps:
        if a.get("executable"):
            USER_APP_EXES.add(a["executable"])
    return apps


async def _take_screenshot_legacy_async():
    from pymobiledevice3.exceptions import InvalidServiceError
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
    from pymobiledevice3.services.dvt.instruments.screenshot import Screenshot
    from pymobiledevice3.services.mobile_image_mounter import auto_mount

    lockdown = await create_using_usbmux()
    try:
        async with DvtProvider(lockdown) as dvt:
            async with Screenshot(dvt) as sc:
                data = await sc.get_screenshot()
    except InvalidServiceError:
        await auto_mount(lockdown)
        async with DvtProvider(lockdown) as dvt:
            async with Screenshot(dvt) as sc:
                data = await sc.get_screenshot()
    if data and not data.startswith(b"\x89PNG"):
        from PIL import Image

        buf = io.BytesIO()
        Image.open(io.BytesIO(data)).save(buf, format="PNG")
        return buf.getvalue()
    return data


async def _capture_coredevice_screenshot(rsd, display_unique_id: str | None = None) -> tuple[bytes, dict | None]:
    from pymobiledevice3.remote.core_device.device_info import DeviceInfoService, select_display
    from pymobiledevice3.remote.core_device.screen_capture_service import ScreenCaptureService

    display_entry = None
    if display_unique_id is None and not DUO_STATE.get("connected"):
        try:
            async with DeviceInfoService(rsd) as info:
                display_entry = select_display(await info.get_display_info())
            if not display_entry.get("primary"):
                display_unique_id = display_entry.get("uniqueId")
        except Exception:
            display_entry = None
    elif DUO_STATE.get("connected") and DUO_STATE.get("primary_display") is False:
        display_unique_id = DUO_STATE.get("display_unique_id")

    async with ScreenCaptureService(rsd) as cap:
        res = await cap.capture_screenshot(display_unique_id=display_unique_id)
    return res["image"], display_entry


async def _take_screenshot_dvt_async():
    from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
    from pymobiledevice3.services.dvt.instruments.screenshot import Screenshot
    from pymobiledevice3.tunneld.api import get_tunneld_devices

    rsds = await get_tunneld_devices()
    if not rsds:
        raise RuntimeError(
            "Tunnel iOS 17+ belum aktif. Jalankan 'D:\\Debugger\\.venv\\Scripts\\pymobiledevice3.exe remote tunneld' sebagai Administrator."
        )
    try:
        data, _ = await _capture_coredevice_screenshot(rsds[0])
        return data
    except Exception as exc:
        logger.debug("CoreDevice full screenshot fallback to DVT: %s", exc)
    async with DvtProvider(rsds[0]) as dvt:
        async with Screenshot(dvt) as sc:
            return await sc.get_screenshot()


DUO_LOCK = threading.Lock()
DUO_STATE = {
    "connected": False,
    "mode": None,
    "fold": None,
    "hinge_angle": None,
    "pitch": None,
    "roll": None,
    "yaw": None,
    "primary_display": None,
    "orientation": None,
    "device_orient": None,
    "is_flat": False,
    "display_id": None,
    "display_unique_id": None,
    "display_count": 0,
    "source": "none",
}


def _extract_deg(val) -> float | None:
    if isinstance(val, dict):
        raw = val.get("value")
        unit = val.get("unit") or {}
        conv = unit.get("converter") or {}
        try:
            coef = float(conv.get("coefficient", 1.0) or 1.0)
            const = float(conv.get("constant", 0.0) or 0.0)
            return float(raw) * coef + const if raw is not None else None
        except (TypeError, ValueError):
            return None
    try:
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def _infer_duo_mode(
    primary_display: bool | None,
    orient: str | None,
    hinge_angle: float | None,
    pitch: float | None = None,
    roll: float | None = None,
    img_w: int = 0,
    img_h: int = 0,
    device_orient: str | None = None,
    is_flat: bool = False,
) -> tuple[str | None, int | None]:
    if primary_display is None and hinge_angle is None:
        return None, None
    # Reconcile transition frames using native pixel bounds if screenshot dims arrived
    if img_w and img_h:
        max_dim = max(img_w, img_h)
        if max_dim >= 2400:
            primary_display = False
        elif max_dim <= 2100:
            primary_display = True

    is_rot_land = (
        orient in ("rot90", "rot270")
        or device_orient in ("landscapeLeft", "landscapeRight")
    )
    is_land = (img_w > img_h) if (img_w and img_h) else is_rot_land

    if primary_display is True:
        if hinge_angle is not None and 15.0 <= hinge_angle <= 165.0:
            return "tent", max(15, min(175, round(hinge_angle)))
        return "closed", 0

    # Inner display (primary_display is False)
    ui_fold = max(0, min(175, round(180.0 - hinge_angle))) if hinge_angle is not None else 0
    if hinge_angle is not None and 20.0 <= hinge_angle < 145.0:
        if is_land:
            is_tabletop = is_flat or (pitch is not None and abs(pitch) > 35.0 and abs(roll or 0.0) < 25.0)
            return ("tabletop" if is_tabletop else "book"), ui_fold
        return "tabletop", ui_fold
    return ("open_l" if is_land else "open_p"), ui_fold


def _update_duo_state(**kwargs) -> None:
    with DUO_LOCK:
        prev_sig = (
            DUO_STATE["mode"],
            DUO_STATE["fold"],
            DUO_STATE["primary_display"],
            DUO_STATE["orientation"],
            DUO_STATE.get("device_orient"),
        )
        DUO_STATE.update(kwargs)
        mode, fold = _infer_duo_mode(
            DUO_STATE["primary_display"],
            DUO_STATE["orientation"],
            DUO_STATE["hinge_angle"],
            DUO_STATE["pitch"],
            DUO_STATE["roll"],
            device_orient=DUO_STATE.get("device_orient"),
            is_flat=bool(DUO_STATE.get("is_flat")),
        )
        if mode is not None:
            DUO_STATE["mode"] = mode
            DUO_STATE["fold"] = fold
        sig = (
            DUO_STATE["mode"],
            DUO_STATE["fold"],
            DUO_STATE["primary_display"],
            DUO_STATE["orientation"],
            DUO_STATE.get("device_orient"),
        )
        if sig != prev_sig:
            logger.info(
                "Duo hardware state: mode=%s fold=%s primary=%s orient=%s hinge=%s displays=%s",
                DUO_STATE["mode"],
                DUO_STATE["fold"],
                DUO_STATE["primary_display"],
                DUO_STATE["orientation"],
                DUO_STATE["hinge_angle"],
                DUO_STATE["display_count"],
            )


async def _poll_springboard_orientation(sp) -> str | None:
    try:
        from pymobiledevice3.services.springboard import SpringBoardServicesService

        async with SpringBoardServicesService(sp) as sb:
            ori = int(await sb.get_interface_orientation())
        return {1: "rot0", 2: "rot180", 3: "rot90", 4: "rot270"}.get(ori)
    except Exception:
        return None


async def _coredevice_monitor_async():
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.remote.core_device.device_info import DeviceInfoService, select_display
    from pymobiledevice3.tunneld.api import get_tunneld_devices

    while True:
        rsd = None
        try:
            rsds = await get_tunneld_devices()
            if not rsds:
                # Non-tunneld / iOS < 17 fallback: still track SpringBoard orientation over USB
                try:
                    ld = await create_using_usbmux()
                    ori = await _poll_springboard_orientation(ld)
                    if ori:
                        _update_duo_state(connected=True, orientation=ori, device_orient=None, source="springboard")
                except Exception:
                    if DUO_STATE.get("connected"):
                        _update_duo_state(connected=False, mode=None, fold=None, hinge_angle=None, device_orient=None, source="none")
                await asyncio.sleep(1.5)
                continue

            rsd = rsds[0]
            if not USER_APP_EXES:
                try:
                    await _get_installed_apps_async_populate()
                except Exception:
                    pass

            caps = {}
            has_coredevice_display = False
            async with DeviceInfoService(rsd) as probe:
                try:
                    caps = await probe.get_motion_capabilities()
                except Exception as exc:
                    logger.debug("get_motion_capabilities unsupported: %s", exc)

                def _apply_disp(dinfo: dict):
                    displays = dinfo.get("displays", [])
                    sel = select_display(dinfo)
                    ori_obj = dinfo.get("orientation") or {}
                    raw_ori = ori_obj.get("currentDeviceOrientation")
                    is_flat = raw_ori in ("faceUp", "faceDown")
                    top_ori = (ori_obj.get("currentDeviceNonFlatOrientation") or raw_ori) if (is_flat or raw_ori is None) else raw_ori
                    _update_duo_state(
                        connected=True,
                        primary_display=bool(sel.get("primary", True)),
                        orientation=sel.get("currentOrientation", "rot0"),
                        device_orient=top_ori,
                        is_flat=is_flat,
                        display_id=sel.get("displayId"),
                        display_unique_id=None if sel.get("primary") else sel.get("uniqueId"),
                        display_count=len(displays),
                        source="coredevice",
                    )

                try:
                    init_disp = await probe.get_display_info()
                    has_coredevice_display = True
                    logger.info("CoreDevice display_info=%s motion_caps=%s", init_disp, caps)
                    _apply_disp(init_disp)
                except Exception as exc:
                    logger.debug("get_display_info failed: %s", exc)
                    ori = await _poll_springboard_orientation(rsd)
                    _update_duo_state(connected=True, orientation=ori or DUO_STATE.get("orientation"), source="coredevice")

            # Each CoreDevice stream_invoke holds _request_lock for its lifetime, so each watcher needs its own service connection.
            async def _watch_displays():
                if not has_coredevice_display:
                    return
                async with DeviceInfoService(rsd) as d_info:
                    async for upd in d_info.display_info_updates():
                        _apply_disp(upd)

            async def _watch_hinge():
                if not caps.get("hingeAngle"):
                    return
                logged_raw = False
                async with DeviceInfoService(rsd) as h_info:
                    async for upd in h_info.hinge_angle_updates(1.0, 0.1):
                        if not logged_raw:
                            logged_raw = True
                            logger.info("CoreDevice hinge_angle sample=%s", upd)
                        ang = _extract_deg(upd.get("angle"))
                        if ang is None:
                            ang = _extract_deg(upd.get("mechanicalAngle"))
                        if ang is not None:
                            _update_duo_state(hinge_angle=round(ang, 1))

            async def _watch_spatial():
                if not caps.get("spatialOrientation"):
                    return
                logged_raw = False
                async with DeviceInfoService(rsd) as s_info:
                    async for upd in s_info.spatial_orientation_updates(2.0, 0.2):
                        if not logged_raw:
                            logged_raw = True
                            logger.info("CoreDevice spatial sample=%s", upd)
                        _update_duo_state(
                            pitch=_extract_deg(upd.get("pitch")),
                            roll=_extract_deg(upd.get("roll")),
                            yaw=_extract_deg(upd.get("yaw")),
                        )

            async def _watch_sb_orient():
                if has_coredevice_display:
                    return
                while True:
                    await asyncio.sleep(1.0)
                    ori = await _poll_springboard_orientation(rsd)
                    if ori and ori != DUO_STATE.get("orientation"):
                        _update_duo_state(orientation=ori)

            await asyncio.gather(_watch_displays(), _watch_hinge(), _watch_spatial(), _watch_sb_orient())
        except Exception as exc:
            logger.debug("coredevice_monitor reconnect: %s", exc)
            if DUO_STATE.get("connected"):
                _update_duo_state(connected=False, source="none")
            await asyncio.sleep(1.5)
        finally:
            if rsd is not None:
                try:
                    await rsd.close()
                except Exception:
                    pass


def coredevice_monitor_worker():
    asyncio.run(_coredevice_monitor_async())


_FAST_LOOP = asyncio.new_event_loop()
threading.Thread(target=_FAST_LOOP.run_forever, daemon=True).start()
_FAST_LOCK = threading.Lock()
_FAST_RSD = None
_FAST_CD_CAP = None
_FAST_DVT = None
_FAST_SC = None


async def _close_fast_conns():
    global _FAST_RSD, _FAST_CD_CAP, _FAST_DVT, _FAST_SC
    for obj in (_FAST_SC, _FAST_DVT, _FAST_CD_CAP, _FAST_RSD):
        if obj is not None:
            try:
                await obj.__aexit__(None, None, None) if hasattr(obj, "__aexit__") else await obj.close()
            except Exception:
                pass
    _FAST_SC = None
    _FAST_DVT = None
    _FAST_CD_CAP = None
    _FAST_RSD = None


async def _fast_get_screenshot_async() -> bytes:
    global _FAST_RSD, _FAST_CD_CAP, _FAST_DVT, _FAST_SC
    from packaging.version import Version
    from pymobiledevice3.exceptions import InvalidServiceError
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.remote.core_device.device_info import DeviceInfoService, select_display
    from pymobiledevice3.remote.core_device.screen_capture_service import ScreenCaptureService
    from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
    from pymobiledevice3.services.dvt.instruments.screenshot import Screenshot
    from pymobiledevice3.services.mobile_image_mounter import auto_mount
    from pymobiledevice3.tunneld.api import get_tunneld_devices

    for attempt in range(2):
        try:
            # 1) Reuse active CoreDevice ScreenCapture connection (supports foldable inner/cover panels)
            if _FAST_CD_CAP is not None:
                uid = DUO_STATE.get("display_unique_id") if DUO_STATE.get("primary_display") is False else None
                res = await asyncio.wait_for(_FAST_CD_CAP.capture_screenshot(display_unique_id=uid), timeout=6.0)
                return res["image"]

            # 2) Reuse active DVT Screenshot connection (older iOS / non-CoreDevice)
            if _FAST_SC is not None:
                return await asyncio.wait_for(_FAST_SC.get_screenshot(), timeout=6.0)

            # 3) Establish fastest supported connection
            rsds = await get_tunneld_devices()
            if rsds:
                _FAST_RSD = rsds[0]
                try:
                    if not DUO_STATE.get("connected"):
                        async with DeviceInfoService(_FAST_RSD) as info:
                            sel = select_display(await info.get_display_info())
                            _update_duo_state(
                                connected=True,
                                primary_display=bool(sel.get("primary", True)),
                                orientation=sel.get("currentOrientation", "rot0"),
                                display_id=sel.get("displayId"),
                                display_unique_id=None if sel.get("primary") else sel.get("uniqueId"),
                                source="coredevice",
                            )
                    _FAST_CD_CAP = ScreenCaptureService(_FAST_RSD)
                    await _FAST_CD_CAP.__aenter__()
                    uid = DUO_STATE.get("display_unique_id") if DUO_STATE.get("primary_display") is False else None
                    res = await asyncio.wait_for(_FAST_CD_CAP.capture_screenshot(display_unique_id=uid), timeout=6.0)
                    return res["image"]
                except Exception as exc:
                    logger.debug("Fast CoreDevice capture fallback to DVT(rsd): %s", exc)
                    try:
                        if _FAST_CD_CAP is not None:
                            await _FAST_CD_CAP.__aexit__(None, None, None)
                    except Exception:
                        pass
                    _FAST_CD_CAP = None
                    _FAST_DVT = DvtProvider(_FAST_RSD)
                    await _FAST_DVT.__aenter__()
                    _FAST_SC = Screenshot(_FAST_DVT)
                    await _FAST_SC.__aenter__()
                    return await asyncio.wait_for(_FAST_SC.get_screenshot(), timeout=6.0)

            # No tunneld RSD: try direct USB lockdown (works on iOS < 17)
            ld = await create_using_usbmux()
            ver = Version(ld.product_version or "0.0")
            if ver >= Version("17.0"):
                raise RuntimeError("Tunnel iOS 17+ belum aktif. Klik Start Tunneld (Admin) di MCP & Connector.")
            try:
                _FAST_DVT = DvtProvider(ld)
                await _FAST_DVT.__aenter__()
            except InvalidServiceError:
                await auto_mount(ld)
                _FAST_DVT = DvtProvider(ld)
                await _FAST_DVT.__aenter__()
            _FAST_SC = Screenshot(_FAST_DVT)
            await _FAST_SC.__aenter__()
            return await asyncio.wait_for(_FAST_SC.get_screenshot(), timeout=6.0)
        except Exception:
            await _close_fast_conns()
            if attempt == 1:
                raise
            await asyncio.sleep(0.4)


def capture_screenshot_bytes(fast: bool = False) -> tuple[bytes, str, int, int]:
    from PIL import Image

    if fast:
        with _FAST_LOCK:
            fut = asyncio.run_coroutine_threadsafe(_fast_get_screenshot_async(), _FAST_LOOP)
            try:
                data = fut.result(timeout=14)
            except Exception:
                fut.cancel()
                try:
                    asyncio.run_coroutine_threadsafe(_close_fast_conns(), _FAST_LOOP).result(timeout=3)
                except Exception:
                    pass
                raise
        img = Image.open(io.BytesIO(data)).convert("RGB")
        orient = DUO_STATE.get("orientation")
        dev_orient = DUO_STATE.get("device_orient")
        if orient in ("rot90", "rot270") and img.width < img.height and dev_orient not in ("portrait", "portraitUpsideDown"):
            img = img.rotate(-90 if orient == "rot90" else 90, expand=True)
        ow, oh = img.width, img.height
        if img.height > 640:
            ratio = 640 / img.height
            img = img.resize((int(img.width * ratio), 640), Image.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=65, optimize=False)
        return buf.getvalue(), "image/jpeg", ow, oh

    try:
        data = asyncio.run(_take_screenshot_dvt_async())
    except Exception as exc:
        logger.debug("tunneld screenshot fallback to legacy: %s", exc)
        data = asyncio.run(_take_screenshot_legacy_async())

    img = Image.open(io.BytesIO(data))
    orient = DUO_STATE.get("orientation")
    dev_orient = DUO_STATE.get("device_orient")
    if orient in ("rot90", "rot270") and img.width < img.height and dev_orient not in ("portrait", "portraitUpsideDown"):
        img = img.rotate(-90 if orient == "rot90" else 90, expand=True)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), "image/png", img.width, img.height
    return data, "image/png", img.width, img.height


async def _syslog_loop_async():
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.syslog import SyslogService

    while True:
        try:
            lockdown = await create_using_usbmux()
            async with SyslogService(service_provider=lockdown) as syslog:
                async for line in syslog.watch():
                    append_log(line)
        except Exception as exc:
            logger.warning("syslog_worker error: %s", exc)
            await asyncio.sleep(3)


def syslog_worker():
    asyncio.run(_syslog_loop_async())


def _crash_dt_key(s: str) -> str:
    m = re.search(r"(\d{4}-\d{2}-\d{2}-\d{6})", s)
    return m.group(1) if m else ""


def _crash_fmt_dt(s: str) -> str:
    m = re.search(r"(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})(\d{2})", s)
    return f"{m.group(1)} {m.group(2)}:{m.group(3)}:{m.group(4)}" if m else ""


async def _list_crashes_async():
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.crash_reports import CrashReportsManager

    lockdown = await create_using_usbmux()
    async with CrashReportsManager(lockdown=lockdown) as crm:
        files = [f.lstrip("/") for f in await crm.ls("/") if f.endswith(".ips") or f.endswith(".crash")]
    files.sort(key=_crash_dt_key, reverse=True)
    return files[:40]


async def _pull_crash_async(name: str, tmpdir: str):
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.crash_reports import CrashReportsManager

    safe_entry = "/" + Path(name.replace("\\", "/").lstrip("/")).name
    lockdown = await create_using_usbmux()
    async with CrashReportsManager(lockdown=lockdown) as crm:
        await crm.pull(tmpdir, safe_entry, progress_bar=False)


def _audit_ipa_file(ipa_path: str) -> dict:
    """Inspect an .ipa archive and return compact metadata, signing, and compression info."""
    import plistlib, zipfile
    p = Path(ipa_path)
    if not p.is_file():
        return {"ok": False, "error": f"File tidak ditemukan: {ipa_path}"}
    disk_bytes = p.stat().st_size
    out: dict = {
        "ok": True,
        "path": str(p),
        "name": p.name,
        "disk_mb": round(disk_bytes / 1048576, 1),
        "uncompressed_mb": 0.0,
        "entries": 0,
        "zip_method": "STORED",
        "config": "Development",
        "bundle_id": "",
        "version": "",
        "build_version": "",
        "min_ios": "",
        "binary_name": "",
        "binary_mb": 0.0,
        "has_codesig": False,
        "has_provision": False,
        "provision_name": "",
        "provision_expires": "",
        "team_id": "",
        "devices_count": 0,
    }
    try:
        with zipfile.ZipFile(p, "r") as z:
            infos = z.infolist()
            out["entries"] = len(infos)
            out["uncompressed_mb"] = round(sum(i.file_size for i in infos) / 1048576, 1)
            names = [i.filename for i in infos]
            out["has_codesig"] = any("_CodeSignature/CodeResources" in n for n in names)
            out["has_provision"] = any(n.endswith("embedded.mobileprovision") for n in names)
            deflated = any(i.compress_type == zipfile.ZIP_DEFLATED for i in infos if i.file_size > 1024)
            out["zip_method"] = "DEFLATE" if deflated else "STORED"
            ip_list = [n for n in names if n.endswith("/Info.plist") and n.count("/") == 2]
            if ip_list:
                pl = plistlib.loads(z.read(ip_list[0]))
                out["bundle_id"] = str(pl.get("CFBundleIdentifier") or "")
                out["version"] = str(pl.get("CFBundleShortVersionString") or "")
                out["build_version"] = str(pl.get("CFBundleVersion") or "")
                out["min_ios"] = str(pl.get("MinimumOSVersion") or "")
                exec_name = str(pl.get("CFBundleExecutable") or "")
                out["binary_name"] = exec_name
                low_e = exec_name.lower()
                if "shipping" in low_e:
                    out["config"] = "Shipping"
                elif "-test" in low_e:
                    out["config"] = "Test"
                app_dir = ip_list[0].rsplit("/", 1)[0]
                bin_entry = f"{app_dir}/{exec_name}"
                if exec_name and bin_entry in names:
                    out["binary_mb"] = round(z.getinfo(bin_entry).file_size / 1048576, 1)
            mp_list = [n for n in names if n.endswith("embedded.mobileprovision") and n.count("/") == 2]
            if mp_list:
                raw = z.read(mp_list[0])
                s = raw.find(b"<?xml")
                e = raw.find(b"</plist>")
                if s >= 0 and e > s:
                    mpl = plistlib.loads(raw[s:e + 8])
                    out["provision_name"] = str(mpl.get("Name") or "")
                    exp = mpl.get("ExpirationDate")
                    out["provision_expires"] = exp.strftime("%Y-%m-%d") if exp else ""
                    ents = mpl.get("Entitlements") or {}
                    app_id = str(ents.get("application-identifier") or "")
                    out["team_id"] = app_id.split(".", 1)[0] if "." in app_id else ""
                    out["devices_count"] = len(mpl.get("ProvisionedDevices") or [])
    except Exception as exc:
        out["ok"] = False
        out["error"] = str(exc)
    return out


SHOTS_DIR = Path.home() / "Pictures" / "iOSDebugger"
CRASH_ARCHIVE_DIR = APP_DIR / "crash_history"


def _save_crash_snapshot(ips_name: str, date_str: str = "", reason: str = "") -> dict:
    """Save live syslog tail + .ips report + parsed metadata to crash_history/."""
    CRASH_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    safe_ips = Path(ips_name.replace("\\", "/").lstrip("/")).name if ips_name else "manual.ips"
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(safe_ips).stem)[:48]
    snap_id = f"{stamp}_{slug}"
    snap_dir = CRASH_ARCHIVE_DIR / snap_id
    snap_dir.mkdir(parents=True, exist_ok=True)

    with LOG_LOCK:
        tail_lines = [line for _, line in list(LOG_BUFFER)[-500:]]
    (snap_dir / "live_logs.txt").write_text("\n".join(tail_lines), encoding="utf-8")

    meta: dict = {
        "id": snap_id,
        "name": safe_ips,
        "date": date_str or _crash_fmt_dt(safe_ips) or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "saved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "reason": reason or "auto",
        "log_lines": len(tail_lines),
        "has_ips": False,
        "app_name": "",
        "os_version": "",
        "signal": "",
        "faulting_thread": "",
    }

    if ips_name and (ips_name.endswith(".ips") or ips_name.endswith(".crash")):
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                asyncio.run(_pull_crash_async(safe_ips, tmpdir))
                target = Path(tmpdir) / safe_ips
                if not target.is_file():
                    matches = list(Path(tmpdir).rglob(safe_ips))
                    target = matches[0] if matches else target
                if target.is_file():
                    raw = target.read_bytes()
                    (snap_dir / "report.ips").write_bytes(raw)
                    meta["has_ips"] = True
                    txt = raw.decode("utf-8", errors="replace")
                    lines = txt.splitlines()
                    if lines:
                        try:
                            hdr = json.loads(lines[0])
                            meta["app_name"] = str(hdr.get("app_name") or "")
                            meta["os_version"] = str(hdr.get("os_version") or "")
                        except Exception:
                            pass
                    if len(lines) > 1:
                        try:
                            body = json.loads("\n".join(lines[1:]))
                            exc = body.get("exception") or {}
                            meta["signal"] = str(exc.get("signal") or exc.get("type") or "")
                            leg = body.get("legacyInfo") or {}
                            tt = leg.get("threadTriggered") or {}
                            meta["faulting_thread"] = str(tt.get("name") or body.get("faultingThread") or "")
                        except Exception:
                            pass
        except Exception as exc:
            logger.warning("Crash snapshot pull .ips failed for %s: %s", safe_ips, exc)

    (snap_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def _list_crash_snapshots() -> list[dict]:
    if not CRASH_ARCHIVE_DIR.is_dir():
        return []
    items: list[dict] = []
    for d in sorted(CRASH_ARCHIVE_DIR.iterdir(), reverse=True):
        mf = d / "meta.json"
        if d.is_dir() and mf.is_file():
            try:
                items.append(json.loads(mf.read_text(encoding="utf-8")))
            except Exception:
                pass
    return items[:100]


def _safe_seg(s, default="x"):
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", s or "").strip("._")
    return s[:48] or default


def _shot_path_ok(p):
    try:
        rp = Path(p).resolve()
        rp.relative_to(SHOTS_DIR.resolve())
        return rp if rp.is_file() else None
    except Exception:
        return None


def _list_shots(limit=300):
    items = []
    if SHOTS_DIR.exists():
        files = sorted(SHOTS_DIR.rglob("*.png"), key=lambda f: f.stat().st_mtime, reverse=True)[:limit]
        for f in files:
            rel = f.relative_to(SHOTS_DIR).parts
            spec = ""
            app_name = ""
            rotate_name = ""
            ts_str = ""
            side = f.with_suffix(".json")
            if side.exists():
                try:
                    meta = json.loads(side.read_text(encoding="utf-8"))
                    spec = meta.get("spec", "")
                    app_name = meta.get("app", "")
                    rotate_name = meta.get("rotate", "")
                    ts_str = meta.get("timestamp", "")
                except Exception:
                    pass
            if not ts_str:
                ts_str = datetime.datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            if len(rel) >= 5:
                app_name = app_name or rel[0]
                device, mode = rel[1], rel[2]
                rotate_name = rotate_name or rel[3]
            elif len(rel) == 4:
                app_name = app_name or "General"
                device, mode = rel[0], rel[1]
                rotate_name = rotate_name or rel[2]
            else:
                app_name = app_name or "General"
                device, mode = "", ""
            items.append({
                "path": str(f), "name": f.name,
                "app": app_name,
                "device": device,
                "mode": mode,
                "rotate": rotate_name,
                "spec": spec,
                "timestamp": ts_str,
            })
    return items


class BridgeHandler(http.server.BaseHTTPRequestHandler):
    def _send_cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, code, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self._send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            html = (UI_DIR / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if path == "/icon.png":
            ico = (UI_DIR / "icon.png").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(ico)))
            self.end_headers()
            self.wfile.write(ico)
            return

        if path == "/three.min.js":
            js = (UI_DIR / "three.min.js").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(js)))
            self.end_headers()
            self.wfile.write(js)
            return

        if path == "/health":
            self._send_json(200, {"ok": True})
            return

        if path == "/warmup":
            _warmup_modules()
            self._send_json(200, {"ok": True})
            return

        if path == "/connector-status":
            tunneld_up = False
            try:
                with socket.create_connection(("127.0.0.1", 49151), timeout=0.3):
                    tunneld_up = True
            except OSError:
                pass
            devs = []
            try:
                devs = get_connected_devices()
            except Exception:
                pass
            mcp_path = Path(r"D:\Debugger\mcp_server.py")
            self._send_json(
                200,
                {
                    "usb_connected": len(devs) > 0,
                    "device": devs[0] if devs else None,
                    "tunneld_running": tunneld_up,
                    "mcp_server_exists": mcp_path.exists(),
                    "mcp_server_path": str(mcp_path),
                },
            )
            return

        if path == "/start-tunneld":
            try:
                exe = r"D:\Debugger\.venv\Scripts\pymobiledevice3.exe"
                ctypes.windll.shell32.ShellExecuteW(
                    None, "runas", "cmd.exe", f'/k "{exe}" remote tunneld', None, 1
                )
                self._send_json(200, {"started": True})
            except Exception as exc:
                logger.exception("/start-tunneld failed")
                self._send_json(500, {"error": str(exc)})
            return

        if path == "/devices":
            try:
                devs = get_connected_devices()
                self._send_json(200, {"devices": devs})
            except Exception as exc:
                logger.exception("/devices failed")
                self._send_json(200, {"devices": [], "error": str(exc)})
            return

        if path == "/apps":
            try:
                apps = get_installed_apps()
                logger.info("/apps returned %d user apps", len(apps))
                self._send_json(200, {"apps": apps})
            except Exception as exc:
                logger.exception("/apps failed")
                self._send_json(200, {"apps": [], "error": str(exc)})
            return

        if path == "/duo-state":
            with DUO_LOCK:
                self._send_json(200, dict(DUO_STATE))
            return

        if path == "/screenshot":
            try:
                qs = urllib.parse.parse_qs(parsed.query)
                fast = qs.get("fast", ["0"])[0] == "1"
                data, ctype, ow, oh = capture_screenshot_bytes(fast=fast)
                with DUO_LOCK:
                    st = dict(DUO_STATE)
                duo_mode, duo_fold = _infer_duo_mode(
                    st["primary_display"], st["orientation"], st["hinge_angle"], st["pitch"], st["roll"], ow, oh, st.get("device_orient"), bool(st.get("is_flat"))
                )
                if getattr(BridgeHandler, "_last_dim", None) != (ow, oh):
                    BridgeHandler._last_dim = (ow, oh)
                    logger.info("/screenshot orig=%dx%d (fast=%s duo_mode=%s primary=%s)", ow, oh, fast, duo_mode, st["primary_display"])
                self.send_response(200)
                self._send_cors()
                self.send_header(
                    "Access-Control-Expose-Headers",
                    "X-Orig-Width, X-Orig-Height, X-Duo-Mode, X-Duo-Fold, X-Duo-Primary, X-Duo-Hinge, X-Duo-Orient, X-Device-Orient",
                )
                self.send_header("X-Orig-Width", str(ow))
                self.send_header("X-Orig-Height", str(oh))
                if duo_mode:
                    self.send_header("X-Duo-Mode", str(duo_mode))
                    self.send_header("X-Duo-Fold", str(duo_fold or 0))
                if st["primary_display"] is not None:
                    self.send_header("X-Duo-Primary", "1" if st["primary_display"] else "0")
                if st["hinge_angle"] is not None:
                    self.send_header("X-Duo-Hinge", str(st["hinge_angle"]))
                if st["orientation"]:
                    self.send_header("X-Duo-Orient", str(st["orientation"]))
                if st.get("device_orient"):
                    self.send_header("X-Device-Orient", str(st["device_orient"]))
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            except (ConnectionAbortedError, BrokenPipeError):
                pass
            except Exception as exc:
                msg = str(exc)
                if "Device is not connected" in msg:
                    if not getattr(BridgeHandler, "_last_disc_warn", False):
                        BridgeHandler._last_disc_warn = True
                        logger.warning("/screenshot skipped: Device USB terputus")
                    self._send_json(503, {"error": "USB iPhone terputus (cek kabel / Trust)"})
                else:
                    logger.exception("/screenshot failed")
                    self._send_json(500, {"error": msg})
            else:
                BridgeHandler._last_disc_warn = False
            return

        if path == "/install-status":
            self._send_json(200, INSTALL_STATE)
            return

        if path == "/pick-ipa":
            logger.info("/pick-ipa called")
            try:
                chosen = _win_pick_dialog("file", "iOS App (*.ipa)|*.ipa")
                self._send_json(200, {"path": chosen or None})
            except Exception as exc:
                logger.exception("/pick-ipa failed")
                self._send_json(500, {"error": str(exc)})
            return

        if path == "/shots":
            self._send_json(200, {"root": str(SHOTS_DIR), "items": _list_shots()})
            return

        if path == "/shot-file":
            q = urllib.parse.parse_qs(parsed.query)
            fp = _shot_path_ok((q.get("p") or [""])[0])
            if not fp:
                self._send_json(404, {"error": "File tidak ditemukan"})
                return
            data = fp.read_bytes()
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/logs":
            qs = urllib.parse.parse_qs(parsed.query)
            since = int(qs.get("since", ["0"])[0])
            with LOG_LOCK:
                items = [{"seq": seq, "line": line} for seq, line in LOG_BUFFER if seq > since]
                last_seq = LOG_SEQ
            self._send_json(200, {"logs": items, "last_seq": last_seq, "current_app": CURRENT_APP})
            return

        if path == "/crashes":
            try:
                files = asyncio.run(_list_crashes_async())
                items = [{"name": f, "date": _crash_fmt_dt(f)} for f in files]
                self._send_json(200, {"crashes": files, "items": items})
            except Exception as exc:
                self._send_json(200, {"crashes": [], "items": [], "error": str(exc)})
            return

        if path == "/ipa-audit":
            q_ia = urllib.parse.parse_qs(parsed.query)
            ipa_p = (q_ia.get("path") or [""])[0].strip()
            self._send_json(200, _audit_ipa_file(ipa_p))
            return

        if path == "/crash-archive":
            self._send_json(200, {"root": str(CRASH_ARCHIVE_DIR), "items": _list_crash_snapshots()})
            return

        if path.startswith("/crash-archive/"):
            snap_id = Path(urllib.parse.unquote(path[len("/crash-archive/"):]).replace("\\", "/").lstrip("/")).name
            snap_dir = CRASH_ARCHIVE_DIR / snap_id
            mf = snap_dir / "meta.json"
            if not snap_dir.is_dir() or not mf.is_file():
                self._send_json(404, {"error": "Snapshot tidak ditemukan"})
                return
            meta = json.loads(mf.read_text(encoding="utf-8"))
            live = (snap_dir / "live_logs.txt").read_text(encoding="utf-8", errors="replace") if (snap_dir / "live_logs.txt").is_file() else ""
            rep = (snap_dir / "report.ips").read_text(encoding="utf-8", errors="replace") if (snap_dir / "report.ips").is_file() else ""
            self._send_json(200, {"meta": meta, "live_logs": live, "report": rep})
            return

        if path.startswith("/crashes/"):
            raw_name = urllib.parse.unquote(path[len("/crashes/"):])
            safe_name = Path(raw_name.replace("\\", "/").lstrip("/")).name
            try:
                with tempfile.TemporaryDirectory() as tmpdir:
                    asyncio.run(_pull_crash_async(safe_name, tmpdir))
                    target = Path(tmpdir) / safe_name
                    if not target.is_file():
                        matches = list(Path(tmpdir).rglob(safe_name))
                        if not matches:
                            raise FileNotFoundError(f"Crash file not pulled: {safe_name}")
                        target = matches[0]
                    data = target.read_bytes()
                self.send_response(200)
                self._send_cors()
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return

        if path == "/build/config/mac":
            cfg = dict(build_core.load_mac_config())
            cfg["keychain_ready"] = build_core.has_keychain_pass()
            self._send_json(200, cfg)
            return

        if path == "/build/profiles":
            self._send_json(200, {"profiles": build_core.list_profiles()})
            return

        if path == "/build/doctor":
            self._send_json(200, build_core.mac_doctor())
            return

        if path == "/build/storage":
            q_bld = urllib.parse.parse_qs(parsed.query)
            path_hint = (q_bld.get("path") or [""])[0]
            self._send_json(200, {
                "mac": build_core.mac_storage(),
                "windows": build_core.windows_storage(path_hint),
            })
            return

        if path == "/build/mac-dirs":
            q_bld = urllib.parse.parse_qs(parsed.query)
            base = (q_bld.get("base") or ["~/UE5"])[0]
            self._send_json(200, build_core.list_mac_dirs(base))
            return

        if path == "/build/active":
            self._send_json(200, build_core.active_jobs())
            return

        if path == "/build/preflight":
            q_bld = urllib.parse.parse_qs(parsed.query)
            pid = (q_bld.get("profile") or ["FamilyFeud"])[0].lower()
            plat = (q_bld.get("platform") or ["IOS"])[0]
            act = (q_bld.get("action") or ["package"])[0]
            profs = {p["id"].lower(): p for p in build_core.list_profiles()}
            prof = profs.get(pid) or build_core.DEFAULT_PROFILE
            self._send_json(200, build_core.preflight_check(prof, plat, act))
            return

        if path == "/build/status":
            threading.Thread(target=build_core.RUNNER.check_remote_active, daemon=True).start()
            self._send_json(200, build_core.RUNNER.status())
            return

        if path == "/build/logs":
            q_bld = urllib.parse.parse_qs(parsed.query)
            since = int((q_bld.get("since") or ["0"])[0])
            self._send_json(200, {"logs": build_core.RUNNER.get_logs(since)})
            return

        if path == "/app/version":
            self._send_json(200, _app_version_info())
            return

        if path == "/ui/commands":
            q_ui = urllib.parse.parse_qs(parsed.query)
            since = int((q_ui.get("since") or ["0"])[0])
            with _UI_CMD_LOCK:
                cmds = [c for c in _UI_CMDS if c["seq"] > since]
                cur_seq = _UI_CMD_SEQ
            self._send_json(200, {"seq": cur_seq, "commands": cmds})
            return

        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        parsed_post = urllib.parse.urlparse(self.path)
        if parsed_post.path == "/crash-archive/save":
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                meta = _save_crash_snapshot(str(body.get("name") or ""), str(body.get("date") or ""), str(body.get("reason") or "auto"))
                self._send_json(200, {"ok": True, "item": meta})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return
        if parsed_post.path == "/crash-archive/open-folder":
            CRASH_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(CRASH_ARCHIVE_DIR))
            self._send_json(200, {"ok": True, "path": str(CRASH_ARCHIVE_DIR)})
            return
        if parsed_post.path == "/crash-archive/delete":
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                snap_id = Path(str(body.get("id") or "").replace("\\", "/").lstrip("/")).name
                snap_dir = CRASH_ARCHIVE_DIR / snap_id
                if snap_id and snap_dir.is_dir():
                    import shutil
                    shutil.rmtree(snap_dir, ignore_errors=True)
                self._send_json(200, {"ok": True})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return
        if parsed_post.path == "/ui/command":
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                cmd = _enqueue_ui_command(body)
                self._send_json(200, {"ok": True, "command": cmd})
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return
        if parsed_post.path == "/app/shutdown":
            def _bye():
                time.sleep(0.15)
                os._exit(0)
            threading.Thread(target=_bye, daemon=True).start()
            self._send_json(200, {"ok": True})
            return
        if parsed_post.path == "/app/restart":
            info = _app_version_info()
            target = info.get("latest_exe") or ""
            _schedule_app_restart(target)
            self._send_json(200, {"ok": True, "restarting_to": target or "self", "version": info.get("latest_version")})
            return
        if parsed_post.path.startswith("/build/"):
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                if parsed_post.path == "/build/config/mac":
                    self._send_json(200, build_core.save_mac_config(body))
                    return
                if parsed_post.path == "/build/mac-keychain":
                    pw = str(body.get("password") or "")
                    build_core.set_mem_keychain_pass(pw)
                    if not pw and not build_core.has_keychain_pass():
                        self._send_json(200, {"ok": True, "keychain_ready": False, "verified": False})
                        return
                    ok_kc, kc_msg = build_core._unlock_mac_keychain(build_core.load_mac_config())
                    if not ok_kc:
                        build_core.set_mem_keychain_pass("")
                    self._send_json(200, {"ok": ok_kc, "keychain_ready": ok_kc, "verified": ok_kc, "error": "" if ok_kc else kc_msg})
                    return
                if parsed_post.path == "/build/profiles":
                    self._send_json(200, build_core.save_profile(body))
                    return
                if parsed_post.path == "/build/open-uproject":
                    up = (body.get("path") or "").strip()
                    if not up:
                        if webview.windows:
                            res = webview.windows[0].create_file_dialog(
                                webview.OPEN_DIALOG,
                                allow_multiple=False,
                                file_types=("Unreal Project (*.uproject)", "All files (*.*)"),
                            )
                            up = res[0] if res else ""
                        else:
                            up = _win_pick_dialog("file", "Unreal Project (*.uproject)|*.uproject|All files (*.*)|*.*")
                    if not up:
                        self._send_json(200, {"cancelled": True})
                        return
                    prof = build_core.register_uproject(up)
                    self._send_json(200, {"ok": True, "profile": prof, "profiles": build_core.list_profiles()})
                    return
                if parsed_post.path == "/build/pick-file":
                    picked = ""
                    if webview.windows:
                        res = webview.windows[0].create_file_dialog(
                            webview.OPEN_DIALOG,
                            allow_multiple=False,
                            file_types=("SSH Key (*.key;*.pem;*)", "All files (*.*)"),
                        )
                        picked = res[0] if res else ""
                    else:
                        picked = _win_pick_dialog("file", "SSH Key (*.key;*.pem;*)|*.key;*.pem;*|All files (*.*)|*.*")
                    self._send_json(200, {"ok": bool(picked), "path": picked, "cancelled": not picked})
                    return
                if parsed_post.path == "/build/pick-output":
                    pid = (body.get("profile") or "FamilyFeud").strip()
                    out_dir = (body.get("output") or "").strip()
                    if not out_dir:
                        if webview.windows:
                            res = webview.windows[0].create_file_dialog(
                                webview.FOLDER_DIALOG,
                                allow_multiple=False,
                            )
                            out_dir = res[0] if res else ""
                        else:
                            out_dir = _win_pick_dialog("folder")
                    if not out_dir:
                        self._send_json(200, {"cancelled": True})
                        return
                    prof = build_core.set_profile_output(pid, out_dir)
                    self._send_json(200, {"ok": True, "output": prof["artifact_out"], "profile": prof, "profiles": build_core.list_profiles()})
                    return
                if parsed_post.path == "/build/set-mac-output":
                    pid = (body.get("profile") or "FamilyFeud").strip()
                    mac_dir = (body.get("mac_dir") or "").strip()
                    if not mac_dir:
                        self._send_json(400, {"error": "Path Mac tidak boleh kosong"})
                        return
                    prof = build_core.set_profile_mac_output(pid, mac_dir)
                    self._send_json(200, {"ok": True, "mac_output_dir": prof["mac_output_dir"], "profile": prof, "profiles": build_core.list_profiles()})
                    return
                if parsed_post.path == "/build/create-mac-dir":
                    res = build_core.create_mac_dir(body.get("parent") or "~/UE5", body.get("name") or "")
                    self._send_json(200 if res.get("ok") else 400, res)
                    return
                if parsed_post.path == "/build/open-win-folder":
                    res = build_core.open_win_folder(body.get("path") or "", create=bool(body.get("create", False)))
                    self._send_json(200 if res.get("ok") else 400, res)
                    return
                if parsed_post.path == "/build/start":
                    pid = (body.get("profile") or "FamilyFeud").lower()
                    profs = {p["id"].lower(): p for p in build_core.list_profiles()}
                    prof = profs.get(pid)
                    if not prof:
                        self._send_json(404, {"error": f"Profile not found: {pid}"})
                        return
                    if body.get("platform"):
                        prof["platform"] = body["platform"]
                    if body.get("config"):
                        prof["config"] = body["config"]
                    if body.get("action"):
                        prof["action"] = body["action"]
                    ok = build_core.RUNNER.start(prof, dry_run=bool(body.get("dry_run", False)))
                    self._send_json(200, {"started": ok, "status": build_core.RUNNER.status()})
                    return
                if parsed_post.path == "/build/stop":
                    build_core.RUNNER.stop()
                    self._send_json(200, {"stopped": True})
                    return
                self._send_json(404, {"error": "Not found"})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return
        if parsed_post.path == "/save-shot":
            try:
                q = urllib.parse.parse_qs(parsed_post.query)
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 64 * 1024 * 1024:
                    self._send_json(400, {"error": "Ukuran gambar tidak valid"})
                    return
                data = self.rfile.read(length)
                app_seg = _safe_seg((q.get("app") or [""])[0] or CURRENT_APP, "General")
                device = _safe_seg((q.get("device") or [""])[0], "device")
                mode = _safe_seg((q.get("mode") or [""])[0], "mode")
                rotate_seg = _safe_seg((q.get("rotate") or [""])[0], "Z0")
                name = _safe_seg((q.get("name") or [""])[0], "shot")
                spec = (q.get("spec") or [""])[0][:1000]
                ts_str = (q.get("timestamp") or [""])[0][:40] or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                folder = SHOTS_DIR / app_seg / device / mode / rotate_seg
                folder.mkdir(parents=True, exist_ok=True)
                fp = folder / f"{name}.png"
                n = 2
                while fp.exists():
                    fp = folder / f"{name}_{n}.png"
                    n += 1
                fp.write_bytes(data)
                fp.with_suffix(".json").write_text(
                    json.dumps({"spec": spec, "app": app_seg, "device": device, "mode": mode, "rotate": rotate_seg, "timestamp": ts_str}, ensure_ascii=False),
                    encoding="utf-8",
                )
                logger.info("Screenshot saved: %s", fp)
                self._send_json(200, {"ok": True, "path": str(fp), "name": fp.name, "app": app_seg, "device": device, "mode": mode, "rotate": rotate_seg, "timestamp": ts_str})
            except Exception as exc:
                logger.exception("/save-shot failed")
                self._send_json(500, {"error": str(exc)})
            return

        if parsed_post.path == "/open-shots-folder":
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                target = SHOTS_DIR
                app_name = body.get("app")
                if app_name and app_name != "ALL":
                    cand = SHOTS_DIR / _safe_seg(app_name, "General")
                    if cand.exists():
                        target = cand
                target.mkdir(parents=True, exist_ok=True)
                subprocess.Popen(["explorer", str(target)])
                self._send_json(200, {"ok": True, "folder": str(target)})
            except Exception as exc:
                logger.exception("/open-shots-folder failed")
                self._send_json(500, {"error": str(exc)})
            return

        if parsed_post.path == "/open-plugin-folder":
            try:
                plugin_dir = Path(r"D:\Debugger\UEPlugin\iOSDebuggerBridge")
                if not plugin_dir.exists():
                    self._send_json(404, {"error": "Folder UE Plugin tidak ditemukan"})
                    return
                subprocess.Popen(["explorer", str(plugin_dir)])
                self._send_json(200, {"ok": True, "path": str(plugin_dir)})
            except Exception as exc:
                logger.exception("/open-plugin-folder failed")
                self._send_json(500, {"error": str(exc)})
            return

        if parsed_post.path == "/open-docs":
            try:
                docs_fp = Path(r"D:\Debugger\README_USAGE.md")
                if not docs_fp.exists():
                    self._send_json(404, {"error": "File dokumentasi tidak ditemukan"})
                    return
                os.startfile(str(docs_fp))
                self._send_json(200, {"ok": True, "path": str(docs_fp)})
            except Exception as exc:
                logger.exception("/open-docs failed")
                self._send_json(500, {"error": str(exc)})
            return

        if parsed_post.path == "/delete-shot":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                fp = _shot_path_ok(body.get("path", ""))
                if not fp:
                    self._send_json(404, {"error": "File tidak ditemukan"})
                    return
                fp.unlink(missing_ok=True)
                fp.with_suffix(".json").unlink(missing_ok=True)
                self._send_json(200, {"ok": True})
            except Exception as exc:
                logger.exception("/delete-shot failed")
                self._send_json(500, {"error": str(exc)})
            return

        if parsed_post.path in ("/copy-file", "/reveal-file"):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                fp = _shot_path_ok(body.get("path", ""))
                if not fp:
                    self._send_json(404, {"error": "File tidak ditemukan"})
                    return
                if parsed_post.path == "/copy-file":
                    ps_lit = str(fp).replace("'", "''")
                    cmd = f"Set-Clipboard -LiteralPath '{ps_lit}'"
                    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                                       timeout=15, creationflags=0x08000000)
                    if r.returncode != 0:
                        raise RuntimeError(r.stderr.strip() or "Set-Clipboard gagal")
                else:
                    subprocess.Popen(["explorer", f"/select,{fp}"])
                self._send_json(200, {"ok": True})
            except Exception as exc:
                logger.exception("%s failed", parsed_post.path)
                self._send_json(500, {"error": str(exc)})
            return

        if parsed_post.path in ("/copy-files", "/export-bundle", "/delete-shots"):
            try:
                import shutil

                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                raw_paths = body.get("paths") or []
                valid_fps = [fp for p in raw_paths if (fp := _shot_path_ok(p)) is not None]
                if not valid_fps:
                    self._send_json(400, {"error": "Tidak ada file screenshot valid yang dipilih"})
                    return

                if parsed_post.path == "/delete-shots":
                    deleted = 0
                    for fp in valid_fps:
                        side = fp.with_suffix(".json")
                        fp.unlink(missing_ok=True)
                        side.unlink(missing_ok=True)
                        deleted += 1
                    self._send_json(200, {"ok": True, "deleted": deleted})
                    return

                specs_text = (body.get("specs_text") or "").strip()
                if parsed_post.path == "/copy-files":
                    clip_paths = list(valid_fps)
                    if specs_text:
                        tmp_dir = Path(tempfile.gettempdir()) / "iOSDebugger_Bundle"
                        tmp_dir.mkdir(parents=True, exist_ok=True)
                        spec_fp = tmp_dir / "specs_info.txt"
                        spec_fp.write_text(specs_text, encoding="utf-8")
                        clip_paths.append(spec_fp)
                    ps_items = ", ".join("'" + str(p).replace("'", "''") + "'" for p in clip_paths)
                    cmd = f"Set-Clipboard -LiteralPath @({ps_items})"
                    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                                       timeout=20, creationflags=0x08000000)
                    if r.returncode != 0:
                        raise RuntimeError(r.stderr.strip() or "Set-Clipboard gagal")
                    self._send_json(200, {"ok": True, "count": len(valid_fps)})
                    return

                # /export-bundle
                export_root = Path.home() / "Pictures" / "iOSDebugger_Exports"
                bundle_dir = export_root / f"Bundle_{datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}"
                bundle_dir.mkdir(parents=True, exist_ok=True)
                for fp in valid_fps:
                    shutil.copy2(fp, bundle_dir / fp.name)
                if specs_text:
                    (bundle_dir / "specs_info.txt").write_text(specs_text, encoding="utf-8")
                subprocess.Popen(["explorer", str(bundle_dir)])
                self._send_json(200, {"ok": True, "path": str(bundle_dir), "count": len(valid_fps)})
            except Exception as exc:
                logger.exception("%s failed", parsed_post.path)
                self._send_json(500, {"error": str(exc)})
            return

        if self.path == "/ui-log":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                msg = self.rfile.read(min(4096, length)).decode("utf-8", errors="replace")
                logger.info("[UI] %s", msg)
                self._send_json(200, {"ok": True})
            except Exception:
                self._send_json(200, {"ok": False})
            return

        if self.path == "/install-ipa-path":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                ipa_path = body.get("path", "")
                if not ipa_path or not os.path.exists(ipa_path):
                    self._send_json(400, {"error": "File IPA tidak ditemukan"})
                    return
                _run_ipa_install_thread(ipa_path, delete_after=False)
                self._send_json(200, {"ok": True})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return

        if parsed_post.path == "/install-ipa-chunk":
            try:
                q = urllib.parse.parse_qs(parsed_post.query)
                upload_id = (q.get("id") or ["default"])[0]
                offset = int((q.get("offset") or ["0"])[0])
                total = max(1, int((q.get("total") or ["1"])[0]))
                length = int(self.headers.get("Content-Length", "0"))
                if offset == 0 or upload_id not in _IPA_UPLOADS:
                    tmp = tempfile.NamedTemporaryFile(suffix=".ipa", delete=False)
                    _IPA_UPLOADS[upload_id] = tmp.name
                    tmp.close()
                tmp_path = _IPA_UPLOADS[upload_id]
                with open(tmp_path, "ab" if offset > 0 else "wb") as f:
                    remaining = length
                    while remaining > 0:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            break
                        f.write(chunk)
                        remaining -= len(chunk)
                received = offset + length
                pct = min(40, int((received / total) * 40))
                INSTALL_STATE.update({
                    "running": True,
                    "percent": pct,
                    "stage": f"Uploading... {received // 1048576}/{max(1, total // 1048576)} MB",
                    "error": "",
                })
                done = received >= total
                if done:
                    _IPA_UPLOADS.pop(upload_id, None)
                    _run_ipa_install_thread(tmp_path, delete_after=True, base_pct=40)
                self._send_json(200, {"ok": True, "done": done, "percent": pct})
            except Exception as exc:
                logger.exception("/install-ipa-chunk failed")
                self._send_json(500, {"error": str(exc)})
            return

        if self.path != "/install-ipa":
            self._send_json(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                self._send_json(400, {"error": "Empty IPA payload"})
                return
            tmp = tempfile.NamedTemporaryFile(suffix=".ipa", delete=False)
            tmp_path = tmp.name
            remaining = length
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                tmp.write(chunk)
                remaining -= len(chunk)
            tmp.close()
            _run_ipa_install_thread(tmp_path, delete_after=True)
            self._send_json(200, {"ok": True})
        except Exception as exc:
            logger.exception("/install-ipa failed")
            self._send_json(500, {"error": str(exc)})

    def log_message(self, format, *args):
        pass


_WARMED = False


def _warmup_modules():
    global _WARMED
    if _WARMED:
        return
    try:
        from PIL import Image  # noqa: F401
        from pymobiledevice3.lockdown import create_using_usbmux  # noqa: F401
        from pymobiledevice3.remote.core_device.device_info import DeviceInfoService  # noqa: F401
        from pymobiledevice3.remote.core_device.screen_capture_service import ScreenCaptureService  # noqa: F401
        from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider  # noqa: F401
        from pymobiledevice3.services.dvt.instruments.screenshot import Screenshot  # noqa: F401
        from pymobiledevice3.services.installation_proxy import InstallationProxyService  # noqa: F401
        _WARMED = True
    except Exception as exc:
        logger.debug("warmup note: %s", exc)


class _LocalServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


_UI_CMD_LOCK = threading.Lock()
_UI_CMDS: list[dict] = []
_UI_CMD_SEQ = 0


def _enqueue_ui_command(body: dict) -> dict:
    global _UI_CMD_SEQ
    ctype = str(body.get("type") or "").strip().lower()
    if ctype not in ("navigate", "click", "set_value", "toast"):
        raise ValueError(f"Unsupported UI command type: {ctype}")
    with _UI_CMD_LOCK:
        _UI_CMD_SEQ += 1
        cmd = {
            "seq": _UI_CMD_SEQ,
            "type": ctype,
            "target": str(body.get("target") or "").strip(),
            "value": str(body.get("value") or ""),
            "ts": time.strftime("%H:%M:%S"),
        }
        _UI_CMDS.append(cmd)
        if len(_UI_CMDS) > 100:
            del _UI_CMDS[:-50]
        return cmd


def _find_latest_dashboard_exe() -> tuple[str, str]:
    import re as _re
    if getattr(sys, "frozen", False):
        exe_path = Path(sys.executable).resolve()
        # dist_dashboard_vXX/IOSDashboard/IOSDashboard.exe -> D:\Debugger
        root = exe_path.parent.parent.parent
    else:
        root = Path(__file__).resolve().parent
    hybrid = root / "tauri-hybrid" / "src-tauri" / "target" / "release" / "ios-dashboard.exe"
    if hybrid.is_file():
        return ("hybrid", str(hybrid))
    best_ver = -1
    best_exe = ""
    if root.exists():
        for d in root.glob("dist_dashboard_v*"):
            m = _re.fullmatch(r"dist_dashboard_v(\d+)", d.name)
            if not m:
                continue
            ver = int(m.group(1))
            cand = d / "IOSDashboard" / "IOSDashboard.exe"
            if cand.is_file() and ver > best_ver:
                best_ver = ver
                best_exe = str(cand)
    return (f"v{best_ver}" if best_ver >= 0 else "", best_exe)


def _app_version_info() -> dict:
    import re as _re
    frozen = bool(getattr(sys, "frozen", False))
    cur_exe = str(Path(sys.executable).resolve()) if frozen else str(Path(__file__).resolve())
    cur_ver = "dev"
    if frozen:
        m = _re.search(r"dist_dashboard_v(\d+)", cur_exe)
        cur_ver = f"v{m.group(1)}" if m else "frozen"
    latest_ver, latest_exe = _find_latest_dashboard_exe()
    cur_num = int(cur_ver[1:]) if cur_ver.startswith("v") and cur_ver[1:].isdigit() else -1
    lat_num = int(latest_ver[1:]) if latest_ver.startswith("v") and latest_ver[1:].isdigit() else -1
    update_available = bool(frozen and latest_exe and lat_num > cur_num)
    return {
        "frozen": frozen,
        "current_exe": cur_exe,
        "current_version": cur_ver,
        "latest_exe": latest_exe or cur_exe,
        "latest_version": latest_ver or cur_ver,
        "update_available": update_available,
    }


def _schedule_app_restart(target_exe: str):
    def _do_restart():
        time.sleep(0.35)
        try:
            if getattr(sys, "frozen", False) and target_exe and Path(target_exe).is_file():
                ps = f"Start-Sleep -Milliseconds 700; Start-Process -FilePath '{target_exe}' -WorkingDirectory '{Path(target_exe).parent}'"
                subprocess.Popen(
                    ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            else:
                exe = sys.executable
                script = str(Path(__file__).resolve())
                ps = f"Start-Sleep -Milliseconds 700; Start-Process -FilePath '{exe}' -ArgumentList '{script}' -WorkingDirectory '{Path(script).parent}'"
                subprocess.Popen(
                    ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
        finally:
            os._exit(0)
    threading.Thread(target=_do_restart, daemon=True).start()


def start_backend():
    build_core.ensure_dirs()
    logger.info("Starting IOSDashboard backend (UI_DIR=%s)", UI_DIR)
    server = _LocalServer((HOST, PORT), BridgeHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=_warmup_modules, daemon=True).start()
    threading.Thread(target=syslog_worker, daemon=True).start()
    threading.Thread(target=coredevice_monitor_worker, daemon=True).start()
    logger.info("HTTP bridge listening on http://%s:%d", HOST, PORT)


if __name__ == "__main__":
    start_backend()
    if os.environ.get("IOSDASHBOARD_HEADLESS") == "1":
        while True:
            time.sleep(3600)
    webview.create_window(
        "IOSDashboard",
        f"http://{HOST}:{PORT}/",
        width=1400,
        height=860,
        min_size=(960, 620),
    )
    webview.start(icon=str(ICON_ICO) if ICON_ICO.exists() else None)
