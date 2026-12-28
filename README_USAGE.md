# iOSDebugger — Panduan Lengkap Penggunaan & Debugging UI Unreal Engine

Dokumentasi lengkap untuk **iOSDebugger** (`iOSDebugger.exe`), integrasi **MCP (`mcp_server.py`)**, dan plugin modular Unreal Engine **`iOSDebuggerBridge`**.

---

## 1. Arsitektur Singkat

1. **Aplikasi Desktop (`D:\Debugger\dist\iOSDebugger\iOSDebugger.exe`)**  
   Menampilkan 3D Viewport iPhone (single & foldable iPhone Duo), Live Mirror / Auto USB, Galeri Screenshot dengan timestamp & filter, Console Logs real-time, Crash Reports (`.ips`), dan IPA Installer.
2. **Backend HTTP & USB Bridge (`D:\Debugger\app.py`, port `127.0.0.1:8765`)**  
   Menghubungkan UI ke iPhone via `pymobiledevice3` (USBMux + CoreDevice Tunneld untuk iOS 17+, pembacaan engsel/orientasi iPhone Duo, syslog, screenshot, install IPA).
3. **MCP Server (`D:\Debugger\mcp_server.py`)**  
   Memungkinkan AI Agent (Antigravity) membaca screenshot live dan syslog langsung dari iPhone saat debugging.
4. **Plugin Modular UE5 (`D:\Debugger\UEPlugin\iOSDebuggerBridge\`)**  
   Plugin ringan tanpa ketergantungan proyek tertentu (*zero-coupling*). Cukup salin ke folder `Plugins/` proyek Unreal Engine mana pun untuk mencetak log UI (`[iOSDebugger][UI]`), cek SafeZone, dan ganti resolusi PIE sesuai device iOS.

---

## 2. Quick Start & Koneksi USB

1. Colokkan iPhone ke PC menggunakan kabel USB dan pilih **Trust This Computer** di layar iPhone.
2. Buka `iOSDebugger.exe`.
3. Jika menggunakan **iOS 17+**:
   - Buka tab **MCP & Connector** di sidebar kiri -> klik **Start Tunneld (Admin)** -> klik **Yes** pada pop-up UAC Windows.
   - Atau langsung klik **Auto USB: OFF** di kanan atas; jika Tunneld belum menyala, aplikasi otomatis memunculkan prompt Admin Tunneld.
4. **Deteksi Otomatis Device & Mode**:
   - Untuk **iPhone Duo**, engsel (`hingeAngle`), orientasi spasial (`pitch/roll/yaw`), dan panel aktif (`Outer Cover` vs `Inner 7.6"`) terbaca otomatis ke mode:
     - `Cover / Closed` (Portrait / Landscape)
     - `Open Portrait` (lipatan tengah sumbu X)
     - `Open Landscape` (lipatan tengah sumbu Y)
     - `Book`, `Tabletop`, `Tent`

---

## 3. Kontrol 3D Viewport, Gizmo & Rotator

- **Mode Alat**:
  - `R`: Aktifkan **Rotate Mode** (cincin X/Y/Z tampil di layar).
  - `V`: Aktifkan **Select Mode** (cursor biasa, tidak memutar mesh).
  - `X` / `Y` / `Z` (saat Rotate Mode): Kunci rotasi hanya pada sumbu tertentu. Tekan huruf yang sama lagi atau `Esc` untuk kembali bebas.
  - `Ctrl + Drag`: Putar dengan **Grid Snap** sesuai sudut dropdown (`5°`, `10°`, `15°`, `45°`, `90°`).
  - `Ctrl + Scroll`: Zoom In / Zoom Out kamera 3D (`50%–220%`).
- **Gizmo Sumbu (pojok kanan atas Viewport)**:
  - Klik sumbu `X`, `Y`, `Z` (atau `-X`, `-Y`, `-Z`) untuk snap kamera ke sisi tersebut.
  - Badge `FPS` di bawah gizmo menampilkan FPS live dari mirror/Auto USB.
- **Kontrol Toolbar Viewport**:
  - **Live Mirror**: Tangkap jendela AirPlay / Window PC secara live 60 FPS ke layar 3D.
  - **Auto USB**: Ambil frame iPhone secara kontinu via USB bridge.
  - **Screenshot HP**: Ambil 1 screenshot resolusi penuh, otomatis cetak timestamp & simpan ke galeri.
  - **Rotate Screen**: Putar isi gambar layar (`0° / 90° / 180° / 270°`).
  - **Cam: L / R**: Pindah posisi kamera notch/cutout saat Landscape (Kiri atau Kanan).
  - **Auto Rotate: ON / OFF**: Otomatis menyelaraskan mesh & mode 3D sesuai orientasi HP.
  - **SafeZone: ON / OFF**: Tampilkan garis batas aman (Notch, Dynamic Island, Home Indicator).
  - **Copy Spec**: Salin spec lengkap (`Device`, `Mode`, `Fold`, `RotX/Y/Z`, `Res`, `SafeZone`) ke clipboard.

> **Tips:** Klik tombol **`?`** kecil di samping fitur yang belum familiar untuk membuka pop-up penjelasan cepat langsung di aplikasi.

---

## 4. Galeri Screenshot, Timestamp & Batch Export

Setiap screenshot otomatis:
1. Dicetak badge timestamp `YYYY-MM-DD HH:mm:ss` di pojok kanan bawah gambar PNG.
2. Disimpan rapi di `Pictures\iOSDebugger\<App>\<Device>\<Mode>\<Rotate>\` beserta file `.json` metadata.

### Fitur di Tab **Screenshots**
- **Filter Lengkap**: Filter berdasarkan `App`, `Tanggal` (`YYYY-MM-DD`), `Jam` (`HH:00-HH:59`), `Mode`, `Cari spec/nama`, dan ubah pengelompokan `Grup: Folder` atau `Grup: Tgl & Jam`.
- **Multi-Select**: Centang kotak di pojok kiri atas kartu, gunakan **Shift+Klik** untuk memilih rentang, atau klik **Pilih Grup** / **Pilih Semua**.
- **Kirim Banyak Foto + Semua Spec Sekaligus**:
  - **Copy Files + Specs**: Menyalin semua file `.png` terpilih **beserta `specs_info.txt`** ke clipboard Windows (`Ctrl+V` langsung ke Explorer, Discord, Slack, atau Jira).
  - **Copy Specs Text**: Menyalin ringkasan teks lengkap semua foto terpilih.
  - **Export Bundle**: Menyalin foto terpilih + `specs_info.txt` ke `Pictures\iOSDebugger_Exports\Bundle_<waktu>\` dan langsung membuka Explorer untuk drag & drop massal.
  - **⠿ Drag Specs**: Seret tombol ini ke Notion/Slack/Jira untuk menempelkan semua spec & info foto terpilih.
- **Drag & Drop Masuk Banyak Foto**: Tarik beberapa file gambar sekaligus dari Explorer ke **Screenshots Gallery** atau **Viewport Stage** untuk memberi timestamp dan menyimpannya secara batch.

---

## 5. Console Logs, Crash Reports & IPA Installer

- **Console Logs**:
  - Pilih `App: Current Open (Auto)` untuk menyaring log hanya dari aplikasi yang sedang terbuka di iPhone, atau `App: All Processes`.
  - Ketik kata kunci (mis. `[iOSDebugger][UI]`) di kotak `Filter logs...`.
  - Klik **Save Log** untuk menyimpan log ke file `.log` sesuai nama aplikasi.
- **Crash Reports**:
  - Buka tab **Crash Reports** saat iPhone terhubung untuk melihat daftar `.ips` dan klik **Save .ips** untuk mengunduh.
- **Install IPA**:
  - Buka tab **Install IPA**, lalu drag & drop file `.ipa` (ukuran berapa pun) atau klik **Pilih File .ipa**.
  - Aplikasi yang sudah terinstall otomatis di-update; progress bar tampil real-time `0%–100%`.

---

## 6. Integrasi MCP (`mcp_server.py`)

Tambahkan konfigurasi berikut di pengaturan MCP Antigravity (bisa disalin via **Copy MCP JSON** di tab **MCP & Connector**):

```json
"ios-debugger": {
  "command": "D:\\Debugger\\.venv\\Scripts\\python.exe",
  "args": ["D:\\Debugger\\mcp_server.py"]
}
```

Dengan MCP aktif, AI agent dapat langsung mengambil data debugging tanpa perlu Anda copy-paste manual:
- `get_ai_debug_bundle`: **1 kali panggil** mengembalikan state hardware iPhone Duo (`mode`, `hinge_angle`, `orientation`, `is_flat`), `current_app`, log UE UI (`[iOSDebugger][UI]`, `[iOSDebugger][UITree]`), log error terakhir, dan 5 screenshot terbaru (opsional `capture_live=true`).
- `get_duo_hardware_state`: Baca status engsel & orientasi iPhone Duo secara live.
- `list_saved_screenshots`: Cari screenshot tersimpan per `app`, `date`, `hour`, atau `mode`.
- `get_ue_ui_logs`: Ambil syslog khusus output UI Unreal Engine (`[iOSDebugger][UI]`, `DPIScale`, `SafeZone`, `WBP_`).
- `take_ios_screenshot`, `get_ios_logs`, `list_ios_devices`, `list_ios_apps`, `list_ios_crashes`.

Atau klik tombol **`Copy AI Prompt`** di toolbar bawah / Galeri Screenshot untuk menyalin context + path screenshot + 15 baris log UE UI terbaru siap `Ctrl+V` ke chat AI.

---

## 7. Plugin Modular Unreal Engine (`iOSDebuggerBridge`)

Plugin `iOSDebuggerBridge` bersifat **100% modular** (tidak bergantung pada kode game tertentu) dan bekerja di **semua proyek Unreal Engine 5.x**.

### Cara Pasang (2 Langkah)
1. Salin seluruh folder `D:\Debugger\UEPlugin\iOSDebuggerBridge` ke dalam proyek Unreal Anda:  
   `<ProjectAnda>\Plugins\iOSDebuggerBridge\`
2. Buka `.uproject` proyek Anda (atau aktifkan lewat **Edit -> Plugins -> Debugging -> iOS Debugger UI Bridge**) lalu compile/jalankan **PIE** atau build **iOS**.

### Console Commands (`~` di UE Editor / Mobile Console)
| Command | Fungsi |
| :--- | :--- |
| `iOSDbg.LogUI 1` | Aktifkan/matikan (`1`/`0`) auto-log `[iOSDebugger][UI]` setiap viewport berubah ukuran atau engsel berubah (default `1` di non-Shipping, `0` di Shipping). |
| `iOSDbg.DumpUI` | Cetak snapshot kondisi UI saat ini: Posture, Hinge°, Viewport `WxH`, Orientation, `DPIScale`, `SafeZone (L,T,R,B)`, dan hingga 8 `UUserWidget` aktif yang terlihat. |
| `iOSDbg.DumpTree` | Telusuri hierarki widget UMG yang terlihat, cetak posisi & ukuran layar (`Pos`, `Size`), lalu tandai otomatis widget yang `CLIP_SAFEZONE` atau `CROSS_CREASE` (terkena lipatan engsel tengah). |
| `iOSDbg.SafeZone 1` | Nyalakan overlay debug SafeZone UE (`r.DebugSafeZone.Mode 0/1/2`). |
| `iOSDbg.SetRes <preset> [scale]` | Ubah ukuran jendela PIE desktop sesuai rasio device iOS (default `scale = 0.5` agar muat di monitor; gunakan `1.0` untuk ukuran penuh). |

**Daftar Preset `iOSDbg.SetRes`**:
- iPhone Duo: `duo_cover_p`, `duo_cover_l`, `duo_open_p`, `duo_open_l`
- iPhone 16 Pro Max: `iphone16pm_p`, `iphone16pm_l`
- iPhone 15/16/14 Pro: `iphone16p_p`, `iphone16p_l`
- iPhone X / XS: `iphonex_p`, `iphonex_l`
- iPad Air 11": `ipadair_p`, `ipadair_l`

### Contoh Output Log di Console Logs `iOSDebugger`
```text
LogiOSDebuggerUI: [iOSDebugger][UI] Reason=ViewportResized Posture=OpenLandscape Hinge=179.4 Viewport=2853x2007 Orientation=Landscape DPIScale=1.350 SafeZone=(L=0.0,T=59.0,R=0.0,B=21.0) Widgets=[WBP_MainHUD_C,WBP_MiniMap_C]
```

### Checklist Cepat Isolasi Bug UI Unreal Engine (4 Langkah)
1. **Semua widget kebesaran/kekecilan di satu posture** -> Cek nilai `DPIScale` pada log `[iOSDebugger][UI]` dan perbaiki `UUserInterfaceSettings` / Custom DPI Rule.
2. **Hanya 1 layar/widget terpotong atau menumpuk** -> Cek widget yang tercatat di `Widgets=[...]`, pastikan dibungkus `USafeZone` dan anchor sudah benar.
3. **UI tidak beradaptasi saat HP dilipat/diputar** -> Filter log `[iOSDebugger][UI]` pada timestamp yang sama dengan screenshot untuk memastikan `ViewportResized` / `HingeChanged` terpanggil.
4. **Elemen UI terkena lipatan tengah iPhone Duo** -> Cek jarak elemen dari tengah `50%` lebar (`OpenLandscape` / `Book`) atau `50%` tinggi (`OpenPortrait` / `Tabletop`).

---

## 8. Troubleshooting

- **Screenshot iOS 17+ gagal / Tunneld tidak jalan**: Klik **Start Tunneld (Admin)** di tab **MCP & Connector** dan pastikan UAC diizinkan.
- **Koneksi USB sering terputus (`Device is not connected`)**: Gunakan kabel USB langsung ke port motherboard/laptop (hindari hub pasif), lalu biarkan **Auto USB** melakukan reconnect otomatis.
- **iPhone Duo `Hinge=-1` di log UE**: SDK iOS yang dipakai untuk compile lebih lama dari iOS 27.1; plugin tetap aman berjalan dan otomatis fallback ke `Portrait` / `Landscape`.
