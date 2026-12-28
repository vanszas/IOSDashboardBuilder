# iOSDebuggerBridge (Modular Unreal Engine 5.x Plugin)

Plugin runtime modular **zero-coupling** untuk membantu debugging UI Unreal Engine (DPI scale, viewport, SafeZone, daftar UMG widget aktif, preset resolusi PIE, dan posture engsel iOS foldable) bersama aplikasi desktop **iOSDebugger**.

Plugin ini **tidak bergantung pada kode proyek tertentu** sehingga dapat langsung disalin ke proyek UE5 mana saja.

---

## Cara Install (2 Langkah)

1. Salin seluruh folder `iOSDebuggerBridge` ke folder `Plugins/` proyek Unreal Engine Anda:
   ```text
   <ProjectAnda>/Plugins/iOSDebuggerBridge/
   ```
2. Aktifkan di `<ProjectAnda>.uproject` (atau lewat **Edit -> Plugins -> Debugging -> iOS Debugger UI Bridge**):
   ```json
   "Plugins": [
     {
       "Name": "iOSDebuggerBridge",
       "Enabled": true
     }
   ]
   ```
3. Compile proyek Anda. `UiOSDebuggerSubsystem` (`UGameInstanceSubsystem`) otomatis aktif tanpa perlu wiring C++ atau Blueprint tambahan.

---

## Console Commands & CVars

| Command / CVar | Keterangan |
| :--- | :--- |
| `iOSDbg.LogUI <0\|1>` | Auto-log `[iOSDebugger][UI]` setiap viewport berubah atau posture engsel berubah (default `1` di Debug/Dev/Test, `0` di Shipping). |
| `iOSDbg.DumpUI` | Cetak snapshot status UI saat ini ke log (`LogiOSDebuggerUI`). |
| `iOSDbg.DumpTree` | Telusuri hierarki widget yang terlihat, cetak `Pos`/`Size`, dan tandai otomatis `CLIP_SAFEZONE` atau `CROSS_CREASE`. |
| `iOSDbg.SafeZone <0\|1\|2>` | Jalankan `r.DebugSafeZone.Mode` untuk menampilkan overlay SafeZone di layar. |
| `iOSDbg.SetRes <preset> [scale]` | Resize jendela PIE desktop sesuai rasio device iOS (default `scale = 0.5`). |

**Preset `iOSDbg.SetRes`**:  
`duo_cover_p`, `duo_cover_l`, `duo_open_p`, `duo_open_l`, `iphone16pm_p`, `iphone16pm_l`, `iphone16p_p`, `iphone16p_l`, `iphonex_p`, `iphonex_l`, `ipadair_p`, `ipadair_l`.

Contoh di UE Editor console (`~`):
```text
iOSDbg.SetRes duo_open_l 0.5
iOSDbg.SafeZone 1
iOSDbg.DumpUI
```

---

## Blueprint Nodes (`Category = "iOSDebugger"`)

Dapat diakses dari **Get Game Instance -> Get Subsystem (UiOSDebuggerSubsystem)**:
- `DumpUIState(Reason)` — Cetak log `[iOSDebugger][UI]` pada momen tertentu.
- `GetUIStateSummary()` — Ambil string ringkasan UI (bisa ditampilkan di widget debug on-screen).
- `GetHingeAngleDegrees()` — Ambil sudut engsel iPhone Duo dalam derajat (`-1` jika perangkat bukan foldable / SDK < iOS 27.1).
- `GetPostureName()` — Ambil posture (`ClosedPortrait`, `ClosedLandscape`, `Book`, `Tent`, `OpenPortrait`, `OpenLandscape`, `Portrait`, `Landscape`).

---

## Contoh Output Log

```text
LogiOSDebuggerUI: [iOSDebugger][UI] Reason=ViewportResized Posture=OpenLandscape Hinge=179.4 Viewport=2853x2007 Orientation=Landscape DPIScale=1.350 SafeZone=(L=0.0,T=59.0,R=0.0,B=21.0) Widgets=[WBP_MainHUD_C,WBP_MiniMap_C]
```

Cocokkan timestamp baris log ini di panel **Console Logs** `iOSDebugger` dengan badge timestamp di pojok kanan bawah screenshot untuk langsung menemukan penyebab bug UI.
