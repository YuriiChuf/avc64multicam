
import os, sys, time, re, subprocess, threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import vlc
import ctypes
from PIL import Image
user32 = ctypes.windll.user32
WM_SIZE = 0x0005
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004

# ---------- настройки ----------
snapshot_dir = {"path": None}
VIDEO_EXTS = {".mov", ".mp4", ".avi", ".mkv", ".m4v", ".ts", ".mts",
              ".m2ts", ".264", ".h264", ".dav", ".flv", ".wmv", ".mpg", ".mpeg"}
def _find_ffprobe():
    candidates = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "ffprobe.exe" if sys.platform.startswith("win") else "ffprobe"),
        r"C:\Program Files\kdenlive\bin\ffprobe.exe",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    import shutil
    p = shutil.which("ffprobe")
    if p:
        return p
    return None

FFPROBE = _find_ffprobe()
if not FFPROBE:
    sys.exit("ffprobe не найден. Положите ffprobe.exe рядом со скриптом "
             "или укажите путь в _find_ffprobe().")
             
FFPROBE_DIR = os.path.dirname(FFPROBE)

_ff_env = os.environ.copy()
_ff_env["PATH"] = FFPROBE_DIR + os.pathsep + _ff_env.get("PATH", "")
alive = {"v": True}

def is_video(name):
    return os.path.splitext(name)[1].lower() in VIDEO_EXTS

# ---------- разбор даты-времени ----------
RE_GROUP = re.compile(r"\d+")

def _parse_datetime(digits):
    """Из строки цифр (12 или 14) собирает нормализованный ключ YYYYMMDDHHMMSS.
    Поддерживает YYYYMMDD... и DDMMYYYY... Возвращает строку или None."""
    n = len(digits)
    cands = []
    if n == 14:
        cands.append((digits[0:4], digits[4:6], digits[6:8], digits[8:10], digits[10:12], digits[12:14]))
        cands.append((digits[4:8], digits[2:4], digits[0:2], digits[8:10], digits[10:12], digits[12:14]))
    elif n == 12:
        cands.append((digits[0:4], digits[4:6], digits[6:8], digits[8:10], digits[10:12], "00"))
        cands.append((digits[4:8], digits[2:4], digits[0:2], digits[8:10], digits[10:12], "00"))
    for y, mo, da, h, mi, se in cands:
        try:
            if not (2000 <= int(y) <= 2099):
                continue
            if not (1 <= int(mo) <= 12 and 1 <= int(da) <= 31):
                continue
            if int(h) > 23 or int(mi) > 59 or int(se) > 59:
                continue
        except ValueError:
            continue
        return f"{y}{mo}{da}{h}{mi}{se}"
    return None

def file_key(name):
    """Возвращает нормализованный момент YYYYMMDDHHMMSS,
    или имя без расширения, если дата-время не найдена."""
    base = os.path.splitext(name)[0]
    groups = [(m.group(), m.start(), m.end()) for m in RE_GROUP.finditer(base)]
    for i in range(len(groups)):
        for j in range(i, len(groups)):
            chunk = base[groups[i][1]:groups[j][2]]
            if re.search(r"[A-Za-z]", chunk):
                break
            digits = "".join(g[0] for g in groups[i:j+1])
            if len(digits) in (12, 14):
                norm = _parse_datetime(digits)
                if norm:
                    return norm
    return base

def display_key(k):
    if len(k) == 14 and k.isdigit():
        return f"{k[0:4]}-{k[4:6]}-{k[6:8]} {k[8:10]}:{k[10:12]}:{k[12:14]}"
    return k

# ---------- ffprobe ----------
def _run_ffprobe(args, timeout=5):
    return subprocess.run(
        [FFPROBE] + args,
        capture_output=True, text=True, timeout=timeout,
        cwd=FFPROBE_DIR, env=_ff_env,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0,
    )

def probe_ok(path):
    if not path or not os.path.isfile(path):
        return False
    try:
        r = _run_ffprobe(
            ["-v", "error",
             "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1",
             path],
            timeout=5,
        )
    except Exception:
        return False
    if r.returncode != 0:
        return False
    out = r.stdout.strip()
    if not out or out.upper() == "N/A":
        return False
    try:
        return float(out) > 0.1
    except ValueError:
        return False

try:
    _r = _run_ffprobe(["-version"], timeout=3)
    if _r.returncode != 0:
        raise RuntimeError
except Exception:
    sys.exit(f"ffprobe не запускается: {FFPROBE}")

# ---------- мастер ----------
def wizard_pick_root(root_win):
    d = filedialog.askdirectory(parent=root_win,
                                title="Выберите корневую папку (внутри папки-каналы)")
    if not d:
        return None
    subs = sorted(s for s in os.listdir(d)
                  if os.path.isdir(os.path.join(d, s)))
    if not subs:
        messagebox.showerror("Ошибка", "В папке нет подпапок", parent=root_win)
        return None
    return d, subs

def wizard_pick_channels(root_win, subs):
    win = tk.Toplevel(root_win)
    win.title("Выберите папки-каналы")
    win.grab_set()
    tk.Label(win, text="Отметьте папки, которые использовать как каналы:").pack(
        anchor="w", padx=8, pady=(8, 4))
    vars_ = []
    for s in subs:
        v = tk.BooleanVar(value=True)
        tk.Checkbutton(win, text=s, variable=v).pack(anchor="w", padx=16)
        vars_.append((s, v))
    result = {"chosen": []}
    def ok():
        result["chosen"] = [s for s, v in vars_ if v.get()]
        win.destroy()
    tk.Button(win, text="Далее", command=ok).pack(pady=8)
    win.wait_window()
    return result["chosen"]

def key_to_sec(k):
    """YYYYMMDDHHMMSS -> условные секунды (можно через datetime)."""
    if len(k) != 14 or not k.isdigit():
        return None
    try:
        import datetime
        dt = datetime.datetime(int(k[0:4]), int(k[4:6]), int(k[6:8]),
                               int(k[8:10]), int(k[10:12]), int(k[12:14]))
        return int(dt.timestamp())
    except ValueError:
        return None

def build_catalog(root_dir, channels):
    # --- проход 1: точное совпадение ---
    per_channel = {} 
    for ch in channels:
        d = os.path.join(root_dir, ch)
        cat = {}
        if os.path.isdir(d):
            for f in os.listdir(d):
                if not is_video(f):
                    continue
                k = file_key(f)
                if k in cat:
                    n = 2
                    while f"{k}#{n}" in cat:
                        n += 1
                    k = f"{k}#{n}"
                cat[k] = f
        per_channel[ch] = cat

    # --- проход 2: спасение сирот в пределах ±1 с ---
    def is_orphan(ch, k):
        base_k = k.split("#")[0]
        return any(base_k not in per_channel[other] for other in channels if other != ch)

    merged = set()

    for ch in channels:
        for k, fn in list(per_channel[ch].items()):
            base_k = k.split("#")[0]
            if (ch, k) in merged:
                continue
            if not is_orphan(ch, base_k):
                continue
            t = key_to_sec(base_k)
            if t is None:
                continue

            best = None 
            for other in channels:
                if other == ch:
                    continue
                for ok, ofn in per_channel[other].items():
                    obase = ok.split("#")[0]
                    if (other, ok) in merged:
                        continue
                    if not is_orphan(other, obase):
                        continue
                    ot = key_to_sec(obase)
                    if ot is None:
                        continue
                    delta = abs(ot - t)
                    if delta <= 1 and (best is None or delta < best[0]):
                        best = (delta, other, ok)

            if best is None:
                continue

            delta, other, ok = best
            per_channel[other][k] = per_channel[other].pop(ok)
            merged.add((ch, k))
            merged.add((other, ok))

    catalogs = per_channel
    all_keys = set()
    for cat in catalogs.values():
        all_keys |= set(cat.keys())

    keys_info = {k: [ch for ch in channels if k in catalogs[ch]] for k in all_keys}
    return catalogs, sorted(keys_info.keys()), keys_info

# ---------- запуск ----------
root = tk.Tk()
root.withdraw()

picked = wizard_pick_root(root)
if not picked:
    sys.exit(0)
BASE, SUBS = picked

CHANNELS = wizard_pick_channels(root, SUBS)
if not CHANNELS:
    sys.exit("Не выбрано ни одного канала")

CATALOGS, KEYS, KEYS_INFO = build_catalog(BASE, CHANNELS)
if not KEYS:
    messagebox.showerror("Ошибка", "Нет видеофайлов", parent=root)
    sys.exit(1)

root.deiconify()
root.title("DVR sync")
try:
    root.state("zoomed")
except tk.TclError:
    root.attributes("-fullscreen", True)
root.minsize(900, 600)

def path_for(ch, key):
    fn = CATALOGS.get(ch, {}).get(key)
    if not fn:
        return None
    return os.path.join(BASE, ch, fn)

# ---------- интерфейс ----------
left = tk.Frame(root, width=300)
left.pack(side="left", fill="y")
left.pack_propagate(False)

tk.Label(left, text=f"Файлы ({' / '.join(CHANNELS)})").pack(anchor="w", padx=4, pady=(4, 2))

listbox = tk.Listbox(left, exportselection=False)
listbox.pack(fill="both", expand=True, padx=4, pady=4)
for k in KEYS:
    listbox.insert("end", display_key(k))

for i, k in enumerate(KEYS):
    if len(KEYS_INFO[k]) == len(CHANNELS):
        listbox.itemconfig(i, {"fg": "black"})
    else:
        listbox.itemconfig(i, {"fg": "#b8860b"})

right = tk.Frame(root)
right.pack(side="left", fill="both", expand=True)

video_frame = tk.Frame(right, bg="black")
video_frame.pack(fill="both", expand=True)

frames = []
for i in range(len(CHANNELS)):
    f = tk.Frame(video_frame, bg="black")
    r, c = divmod(i, 2)
    f.grid(row=r, column=c, sticky="nsew", padx=1, pady=1)
    video_frame.grid_rowconfigure(r, weight=1)
    video_frame.grid_columnconfigure(c, weight=1)
    frames.append(f)

full_frame = tk.Frame(video_frame, bg="black")
full_frame.grid(row=0, column=0, rowspan=2, columnspan=2, sticky="nsew")
full_frame.grid_remove() 
bar = tk.Frame(right)
bar.pack(fill="x", side="bottom")

# ---------- VLC ----------
instances, players = [], []
for _ in CHANNELS:
    inst = vlc.Instance(
        "--no-video-title-show", "--quiet", "--no-osd",
        "--clock-jitter=0", "--clock-synchro=0",
        "--aout=directsound", "--start-paused",
    )
    p = inst.media_player_new()
    instances.append(inst)
    players.append(p)

root.update_idletasks()
for i, p in enumerate(players):
    wid = frames[i].winfo_id()
    if sys.platform.startswith("win"):
        p.set_hwnd(wid)
    elif sys.platform == "darwin":
        p.set_nsobject(wid)
    else:
        p.set_xwindow(wid)

def poke_vlc_resize(hwnd_frame, w, h):
    child = user32.FindWindowExW(hwnd_frame, 0, None, None)
    if child:
        user32.SetWindowPos(child, 0, 0, 0, w, h, SWP_NOMOVE | SWP_NOZORDER)
        user32.SendMessageW(child, WM_SIZE, 0, 0)
        
# ---------- разворот по клику на кнопку ----------
def toggle_maximize(i):
    if state.get("maximized") == i:
        # возврат
        for k in range(len(CHANNELS)):
            frames[k].place_forget()
        for k in range(len(CHANNELS)):
            r, c = divmod(k, 2)
            frames[k].grid(row=r, column=c, sticky="nsew",
                           padx=1, pady=1, rowspan=1, columnspan=1)
        state["maximized"] = None
    else:
        # разворот
        for k in range(len(CHANNELS)):
            frames[k].grid_forget()
        frames[i].place(x=0, y=0, relwidth=1, relheight=1)
        frames[i].lift()
        state["maximized"] = i
    video_frame.update()
    root.update()
    def poke():
        f = frames[i] if state.get("maximized") is not None else None
        if f:
            poke_vlc_resize(f.winfo_id(), f.winfo_width(), f.winfo_height())
    root.after(200, poke)
    
# ---------- проверка битых ----------
bad_files = set()
checked_files = set()
checking = {"v": True}

def mark_bad(i):
    try:
        bad_files.add(i)
        checked_files.add(i)
        listbox.itemconfig(i, {"fg": "gray"})
    except Exception:
        pass

def check_files_async():
    def worker():
        for i, k in enumerate(KEYS):
            if not alive["v"]:
                return
            ok = True
            for ch in CHANNELS:
                p = path_for(ch, k)
                if p is None:
                    continue
                if not probe_ok(p):
                    ok = False
                    break
            if not alive["v"]:
                return
            if not ok:
                root.after(0, lambda idx=i: mark_bad(idx))
            else:
                root.after(0, lambda idx=i: checked_files.add(idx))
        if alive["v"]:
            root.after(0, lambda: checking.__setitem__("v", False))
    threading.Thread(target=worker, daemon=True).start()

check_files_async()

# ---------- звук ----------
audio_vars = []
audio_checkbuttons = []
auto_audio_var = tk.BooleanVar(value=True)

state = {"idx": 0, "paused": False, "updating": False,
         "ready": False, "advancing": False, "unmuting": False,
         "maximized": None}

def apply_audio(current_key):
    present = [i for i, ch in enumerate(CHANNELS) if path_for(ch, current_key) is not None]
    if not present:
        return

    if auto_audio_var.get():
        active = {present[0]}
    else:
        active = {i for i in present if audio_vars[i].get()}

    for i, p in enumerate(players):
        if i in active:
            p.audio_set_mute(0)
            p.audio_set_volume(100)
        else:
            p.audio_set_mute(1)

def on_auto_toggle():
    for cb in audio_checkbuttons:
        cb.config(state="disabled" if auto_audio_var.get() else "normal")
    apply_audio(KEYS[state["idx"]])


def make_audio_toggle(i):
    v = tk.BooleanVar(value=(i == 0))
    def on_toggle(idx=i, var=v):
        if auto_audio_var.get():
            auto_audio_var.set(False)
            on_auto_toggle()
        apply_audio(KEYS[state["idx"]])
    cb = tk.Checkbutton(audio_frame, text=CHANNELS[i], variable=v, command=on_toggle)
    cb.pack(side="left", padx=2)
    audio_vars.append(v)
    audio_checkbuttons.append(cb)

# ---------- загрузка ----------
def load(idx):
    idx %= len(KEYS)

    skipped = 0
    while idx in bad_files:
        idx = (idx + 1) % len(KEYS)
        skipped += 1
        if skipped >= len(KEYS):
            root.title("⚠ Все файлы битые")
            return

    state["idx"] = idx
    state["ready"] = False
    state["advancing"] = False
    state["unmuting"] = False
    key = KEYS[idx]

    for p in players:
        p.audio_set_mute(1)

    for i, ch in enumerate(CHANNELS):
        pth = path_for(ch, key)
        if pth is None:
            players[i].stop()
        else:
            players[i].set_media(instances[i].media_new(pth))

    for i, p in enumerate(players):
        if path_for(CHANNELS[i], key) is not None:
            p.set_pause(1)
    for i, p in enumerate(players):
        if path_for(CHANNELS[i], key) is not None:
            p.play()
    for i, p in enumerate(players):
        if path_for(CHANNELS[i], key) is not None:
            p.set_pause(1)

    root.title(f"DVR sync — {display_key(key)}  [{idx + 1}/{len(KEYS)}]")
    time_slider.set(0)
    listbox.selection_clear(0, "end")
    listbox.selection_set(idx)
    listbox.see(idx)
    for i, ch in enumerate(CHANNELS):
        present = path_for(ch, key) is not None
        audio_checkbuttons[i].config(
            state="normal" if present and not auto_audio_var.get() else "disabled"
        )

    _wait_ready(time.time(), key)

def _wait_ready(t0, key):
    present = [i for i, ch in enumerate(CHANNELS) if path_for(ch, key) is not None]
    if not present:
        _start_all()
        return
    ready = all(
        players[i].get_state() == vlc.State.Paused and players[i].get_length() > 0
        for i in present
    )
    if ready:
        _start_all()
        return
    if time.time() - t0 > 8.0:
        _start_all()
        return
    root.after(50, lambda: _wait_ready(t0, key))

def _start_all():
    for p in players:
        p.set_time(0)
    for p in players:
        p.set_time(0)
    for p in players:
        p.set_pause(0)
    state["paused"] = False
    state["ready"] = True
    root.after(200, _resync)
    root.after(300, _maybe_unmute)
    apply_display_mode()

def _resync():
    times = [p.get_time() for p in players if p.get_length() > 0]
    if not times:
        return
    t = max(times)
    for p in players:
        if p.get_length() > 0 and abs(p.get_time() - t) > 60:
            p.set_time(t)

def _maybe_unmute(t_start=None):
    if t_start is None:
        t_start = time.time()
    if state.get("unmuting"):
        return
    _resync()
    active = [p for p in players if p.get_length() > 0]
    playing = all(p.get_state() == vlc.State.Playing and p.get_time() > 0 for p in active)
    times = [p.get_time() for p in active]
    spread = (max(times) - min(times)) if times else 0
    if playing and spread <= 80:
        state["unmuting"] = True
        apply_audio(KEYS[state["idx"]])
        return
    if time.time() - t_start > 3.0:
        state["unmuting"] = True
        apply_audio(KEYS[state["idx"]])
        return
    root.after(50, lambda: _maybe_unmute(t_start))

# ---------- управление ----------
def next_file(_=None):
    load(state["idx"] + 1)

def prev_file(_=None):
    load(state["idx"] - 1)

def toggle_pause(_=None):
    state["paused"] = not state["paused"]
    for p in players:
        p.set_pause(1 if state["paused"] else 0)

def seek_abs(value):
    if state["updating"]:
        return
    length = players[0].get_length()
    if length <= 0:
        return
    t = int(int(value) * length / 1000)
    for p in players:
        p.set_time(t)

def seek_rel(delta_ms):
    t = players[0].get_time()
    for p in players:
        p.set_time(max(0, t + delta_ms))

def on_list_select(_=None):
    sel = listbox.curselection()
    if not sel:
        return
    idx = sel[0]

    if idx not in bad_files and idx not in checked_files:
        key = KEYS[idx]
        ok = True
        for ch in CHANNELS:
            pth = path_for(ch, key)
            if pth and not probe_ok(pth):
                ok = False
                break
        if not ok:
            mark_bad(idx)
        else:
            checked_files.add(idx)

    if idx in bad_files:
        listbox.selection_clear(0, "end")
        listbox.selection_set(state["idx"])
        root.title(f"⚠ Битый: {display_key(KEYS[idx])}")
        return

    if idx != state["idx"]:
        load(idx)

listbox.bind("<<ListboxSelect>>", on_list_select)

time_slider = ttk.Scale(bar, from_=0, to=1000, orient="horizontal", command=seek_abs)
time_slider.pack(fill="x", padx=6, pady=(4, 0))

btn_bar = tk.Frame(bar)
btn_bar.pack(fill="x", padx=6, pady=4)

ttk.Button(btn_bar, text="⏮ Пред",  command=prev_file).pack(side="left", padx=2)
ttk.Button(btn_bar, text="⏪ -5с",   command=lambda: seek_rel(-5000)).pack(side="left", padx=2)
ttk.Button(btn_bar, text="⏯ Пауза", command=toggle_pause).pack(side="left", padx=2)
ttk.Button(btn_bar, text="⏩ +5с",   command=lambda: seek_rel(5000)).pack(side="left", padx=2)
ttk.Button(btn_bar, text="След ⏭",  command=next_file).pack(side="left", padx=2)
expand_panel = tk.Frame(btn_bar)
expand_panel.pack(side="left", padx=(16, 2))

expand_buttons = []
for i in range(len(CHANNELS)):
    r, c = divmod(i, 2)
    b = ttk.Button(expand_panel, text=CHANNELS[i], width=6,
                   command=lambda idx=i: toggle_maximize(idx))
    b.grid(row=r, column=c, padx=2, pady=1)
    expand_buttons.append(b)
    
audio_frame = tk.Frame(btn_bar)
audio_frame.pack(side="left", padx=(20, 2))

cb_auto = tk.Checkbutton(audio_frame, text="Авто", variable=auto_audio_var,
                         command=on_auto_toggle)
cb_auto.pack(side="left", padx=(0, 6))

for i in range(len(CHANNELS)):
    make_audio_toggle(i)
    audio_checkbuttons[i].config(state="disabled")
    
# fit / stretch16 / crop16   
mode_frame = tk.Frame(btn_bar)
mode_frame.pack(side="left", padx=(20, 2))
display_mode = tk.StringVar(value="stretch16") 

DISPLAY_MODES = [
    ("Как есть", "fit"),
    ("Растянуть 16:9", "stretch16"),
    ("Обрезать до 16:9", "crop16"),
]
tk.Label(mode_frame, text="Вид:").pack(side="left")
cb_mode = ttk.Combobox(mode_frame, state="readonly", width=16,
                       values=[t for t, _ in DISPLAY_MODES])
_default_idx = next((i for i, (_, v) in enumerate(DISPLAY_MODES)
                     if v == display_mode.get()), 0)
cb_mode.current(_default_idx)
cb_mode.pack(side="left", padx=(4, 0))

def on_mode_change(_event=None):
    idx = cb_mode.current()
    if 0 <= idx < len(DISPLAY_MODES):
        display_mode.set(DISPLAY_MODES[idx][1])
        apply_display_mode()

cb_mode.bind("<<ComboboxSelected>>", on_mode_change)


def apply_display_mode():
    mode = display_mode.get()
    for p in players:
        if p.get_length() <= 0:
            continue
        try:
            if mode == "fit":
                p.video_set_aspect_ratio(None)
                p.video_set_crop_geometry(None)
            elif mode == "stretch16":
                p.video_set_aspect_ratio("16:9")
                p.video_set_crop_geometry(None)
            elif mode == "crop16":
                p.video_set_aspect_ratio(None)
                p.video_set_crop_geometry("16:9")
        except Exception:
            pass

def apply_display_to_image(path, mode):
    """Приводит сохранённый кадр к тому же виду, что VLC показывает на экране."""
    if mode == "fit":
        return path
    im = Image.open(path)
    w, h = im.size

    if mode == "stretch16":
        # растянуть до 16:9, сохраняя ширину (или высоту — как VLC в окне)
        target_h = int(w * 9 / 16)
        im2 = im.resize((w, target_h), Image.LANCZOS)
        im2.save(path)
        return path

    if mode == "crop16":
        # обрезать по центру до 16:9
        target_h = int(w * 9 / 16)
        if target_h <= h:
            top = (h - target_h) // 2
            im2 = im.crop((0, top, w, top + target_h))
        else:
            target_w = int(h * 16 / 9)
            left = (w - target_w) // 2
            im2 = im.crop((left, 0, left + target_w, h))
        im2.save(path)
        return path

    return path

def save_frame():
    import datetime
    from PIL import Image

    active = [i for i, p in enumerate(players) if p.get_length() > 0]
    if state.get("maximized") is not None:
        active = [state["maximized"]]
    if not active:
        root.title("Нет активных каналов")
        return

    was_playing = not state.get("paused", False)
    if was_playing:
        for i in active:
            players[i].set_pause(1)
        state["paused"] = True

    if not snapshot_dir["path"] or not os.path.isdir(snapshot_dir["path"]):
        d = filedialog.askdirectory(parent=root, title="Куда сохранять снимки?")
        if not d:
            if was_playing:
                for i in active:
                    players[i].set_pause(0)
                state["paused"] = False
            return
        snapshot_dir["path"] = d

    outdir = snapshot_dir["path"]
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    subdir = os.path.join(outdir, f"frame_{ts}")
    os.makedirs(subdir, exist_ok=True)

    def take():
        paths = {}
        for i in active:
            path = os.path.join(subdir, f"{CHANNELS[i]}.png")
            players[i].video_take_snapshot(0, path, 0, 0)
            paths[i] = path

        def check():
            missing = [p for p in paths.values() if not os.path.isfile(p)]
            if missing and time.time() - t0 < 5.0:
                root.after(100, check)
                return
            mode = display_mode.get()
            for p in paths.values():
                if os.path.isfile(p):
                    try:
                        apply_display_to_image(p, mode)
                    except Exception:
                        pass
            # 4. снять с паузы, если ставили
            if was_playing:
                for i in active:
                    players[i].set_pause(0)
                state["paused"] = False
            ok = len([p for p in paths.values() if os.path.isfile(p)])
            root.title(f"Сохранено {ok}/{len(paths)} → {subdir}")
        t0 = time.time()
        root.after(150, check)

    root.after(150, take)

ttk.Button(btn_bar, text="📷 Кадр", command=save_frame).pack(side="left", padx=(12, 2))

time_label = tk.Label(btn_bar, text="00:00 / 00:00")
time_label.pack(side="right", padx=6)


def fmt(ms):
    s = max(0, ms // 1000)
    return f"{s // 60:02d}:{s % 60:02d}"

def tick():
    if players:
        p0 = players[0]
        length = p0.get_length()
        cur = p0.get_time()
        if length > 0:
            state["updating"] = True
            time_slider.set(int(cur * 1000 / length))
            state["updating"] = False
            time_label.config(text=f"{fmt(cur)} / {fmt(length)}")
            active = [p for p in players if p.get_length() > 0]
            if (state.get("ready")
                    and not state.get("advancing")
                    and cur > 1000
                    and active
                    and all(p.get_time() >= p.get_length() - 300 for p in active)):
                state["advancing"] = True
                root.after(300, _advance)
    root.after(300, tick)

def _advance():
    next_file()

root.bind("<Right>",         lambda e: next_file())
root.bind("<Left>",          lambda e: prev_file())
root.bind("<space>",         lambda e: toggle_pause())
root.bind("<Control-Right>", lambda e: seek_rel(5000))
root.bind("<Control-Left>",  lambda e: seek_rel(-5000))
root.bind("<Escape>",        lambda e: root.attributes("-fullscreen", False))

def on_close():
    alive["v"] = False
    root.destroy()
    sys.exit(0)

root.protocol("WM_DELETE_WINDOW", on_close)

load(0)
tick()
root.mainloop()
