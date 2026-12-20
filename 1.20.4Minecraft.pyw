import ctypes
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import traceback
import uuid

MC_VERSION = "1.20.4"
RAM_OPTIONS = ["2 GB", "3 GB", "4 GB", "5 GB", "6 GB", "8 GB", "12 GB", "16 GB"]
LOADER_OPTIONS = ("Vanilla", "Fabric", "Forge")

MODDED_INSTANCE_SUBFOLDERS = (
    "assets",
    "bariton",
    "config",
    "crash-reports",
    "data packs",
    "libraries",
    "logs",
    "mods",
    "resourcepacks",
    "runtime",
    "saves",
    "screenshots",
    "shaderpacks",
)


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def get_hidden_kwargs():
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        kw["startupinfo"] = si
    return kw


def _apply_silent_windows_flags(kwargs: dict) -> dict:
    if os.name == "nt":
        no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        new_con = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        cf = kwargs.get("creationflags", 0)
        kwargs["creationflags"] = (cf & ~new_con) | no_win

        si = kwargs.get("startupinfo")
        if si is None:
            si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        kwargs["startupinfo"] = si

        if "stdin" not in kwargs:
            kwargs["stdin"] = subprocess.DEVNULL
        if "stdout" not in kwargs:
            kwargs["stdout"] = subprocess.DEVNULL
        if "stderr" not in kwargs:
            kwargs["stderr"] = subprocess.DEVNULL
    return kwargs


_orig_popen = subprocess.Popen
_orig_run = subprocess.run


def _silent_popen(*args, **kwargs):
    _apply_silent_windows_flags(kwargs)
    return _orig_popen(*args, **kwargs)


def _silent_run(*args, **kwargs):
    _apply_silent_windows_flags(kwargs)
    return _orig_run(*args, **kwargs)


subprocess.Popen = _silent_popen
subprocess.run = _silent_run


def is_minecraft_window_open(target_pid: int | None = None) -> bool:
    """Yalnızca gerçek Minecraft oyun penceresi açıldığında True döndürür."""
    if os.name != "nt":
        return False

    user32 = ctypes.windll.user32
    enum_windows_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    found = False

    def _callback(hwnd, _lparam):
        nonlocal found
        if not user32.IsWindowVisible(hwnd):
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True

        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True

        low_title = title.lower()
        if "r4tkin" in low_title:
            return True

        rect = RECT()
        width = 0
        height = 0
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            width = rect.right - rect.left
            height = rect.bottom - rect.top

        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        is_mc_title = ("minecraft" in low_title)
        is_game_sized = (width >= 640 and height >= 360)

        if is_mc_title and is_game_sized:
            if target_pid is None or pid.value == target_pid:
                found = True
                return False

        return True

    try:
        user32.EnumWindows(enum_windows_proc(_callback), 0)
    except Exception:
        return False

    return found


def ensure_mll_installed():
    try:
        import minecraft_launcher_lib as mll  # type: ignore
        return mll
    except ImportError:
        root_tmp = tk.Tk()
        root_tmp.withdraw()
        try:
            res = _silent_run(
                [sys.executable, "-m", "pip", "install", "--quiet", "minecraft-launcher-lib"],
                text=True,
            )
            if res.returncode != 0:
                raise RuntimeError((res.stderr or res.stdout or "pip kurulumu başarısız.").strip())
            import minecraft_launcher_lib as mll  # type: ignore
            return mll
        except Exception as exc:
            messagebox.showerror(
                "Kütüphane Kurulum Hatası",
                f"minecraft-launcher-lib otomatik kurulamadı:\n\n{exc}",
            )
            sys.exit(1)
        finally:
            try:
                root_tmp.destroy()
            except Exception:
                pass


mll = ensure_mll_installed()


def get_script_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


SCRIPT_DIR = get_script_dir()
GAME_DIR = os.path.join(SCRIPT_DIR, "minecraft")
INSTANCES_DIR = os.path.join(GAME_DIR, "instances")
CONFIG_FILE = os.path.join(GAME_DIR, "r4tkin_config.json")


def get_instance_dir(loader: str) -> str:
    return os.path.join(INSTANCES_DIR, f"{MC_VERSION} {loader}")


def ensure_base_game_dir():
    os.makedirs(GAME_DIR, exist_ok=True)
    os.makedirs(INSTANCES_DIR, exist_ok=True)
    os.makedirs(os.path.join(GAME_DIR, "versions"), exist_ok=True)

    lp_path = os.path.join(GAME_DIR, "launcher_profiles.json")
    if not os.path.isfile(lp_path):
        with open(lp_path, "w", encoding="utf-8") as lf:
            json.dump({"profiles": {}, "clientToken": str(uuid.uuid4())}, lf, indent=2)


def prepare_instance_dir(loader: str) -> str:
    """Seçilen yükleyiciye göre klasörü hazırlar. Vanilla'da mods/ek klasör açmaz."""
    ensure_base_game_dir()
    inst_dir = get_instance_dir(loader)

    if loader == "Vanilla":
        os.makedirs(inst_dir, exist_ok=True)
        return inst_dir

    os.makedirs(inst_dir, exist_ok=True)
    for sub in MODDED_INSTANCE_SUBFOLDERS:
        os.makedirs(os.path.join(inst_dir, sub), exist_ok=True)

    lp_path = os.path.join(inst_dir, "launcher_profiles.json")
    if not os.path.isfile(lp_path):
        with open(lp_path, "w", encoding="utf-8") as lf:
            json.dump({"profiles": {}, "clientToken": str(uuid.uuid4())}, lf, indent=2)

    return inst_dir


def offline_uuid(username: str) -> str:
    digest = hashlib.md5(f"OfflinePlayer:{username}".encode("utf-8")).digest()
    return str(uuid.UUID(bytes=digest, version=3))


def get_installed_versions():
    vdir = os.path.join(GAME_DIR, "versions")
    if not os.path.isdir(vdir):
        return set()
    found = set()
    for name in os.listdir(vdir):
        p = os.path.join(vdir, name)
        if not os.path.isdir(p):
            continue
        if os.path.isfile(os.path.join(p, f"{name}.json")):
            found.add(name)
            continue
        for fname in os.listdir(p):
            if fname.endswith(".json") and fname != "install_profile.json":
                found.add(name)
                break
    return found


def read_version_json(version_id: str):
    vdir = os.path.join(GAME_DIR, "versions", version_id)
    vjson = os.path.join(vdir, f"{version_id}.json")
    if not os.path.isfile(vjson) and os.path.isdir(vdir):
        for fname in os.listdir(vdir):
            if fname.endswith(".json") and fname != "install_profile.json":
                vjson = os.path.join(vdir, fname)
                break
    if not os.path.isfile(vjson):
        return None
    with open(vjson, "r", encoding="utf-8") as f:
        return json.load(f)


def find_loader_profile(loader: str):
    if loader == "Vanilla":
        if MC_VERSION in get_installed_versions():
            return MC_VERSION
        return None

    key = loader.lower()
    matches = []
    for vname in get_installed_versions():
        low = vname.lower()
        if key not in low:
            continue
        if MC_VERSION in low:
            matches.append(vname)
            continue
        data = read_version_json(vname)
        if isinstance(data, dict) and str(data.get("inheritsFrom", "")).strip() == MC_VERSION:
            matches.append(vname)
    if matches:
        return sorted(matches, reverse=True)[0]
    return None


def ensure_java_17(version_data, callback):
    required_major = 17
    if isinstance(version_data, dict):
        jver = version_data.get("javaVersion")
        if isinstance(jver, dict) and isinstance(jver.get("majorVersion"), int):
            required_major = jver["majorVersion"]

    runtimes = ("java-runtime-gamma", "java-runtime-delta", "java-runtime-epsilon")
    if required_major >= 21:
        runtimes = ("java-runtime-delta", "java-runtime-epsilon", "java-runtime-gamma")

    for rname in runtimes:
        try:
            exe = mll.runtime.get_executable_path(rname, GAME_DIR)
            if exe and os.path.isfile(exe):
                return exe
        except Exception:
            pass

    for rname in runtimes:
        try:
            mll.runtime.install_jvm_runtime(rname, GAME_DIR, callback=callback)
            exe = mll.runtime.get_executable_path(rname, GAME_DIR)
            if exe and os.path.isfile(exe):
                return exe
        except Exception:
            continue

    return None


class R4tkin1204Launcher:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"R4TKIN // {MC_VERSION} Fabric, Vanilla & Forge")
        self.root.geometry("540x430")
        self.root.resizable(False, False)

        # Koyu tema + yumuşak koyu kırmızı palet
        self.bg_main = "#121012"
        self.bg_card = "#1c1618"
        self.bg_input = "#261c20"
        self.accent_red = "#8f2430"
        self.accent_hover = "#a82b39"
        self.fg_text = "#f2ecee"
        self.fg_muted = "#a8989e"
        self.border_red = "#3b171c"

        self.root.configure(bg=self.bg_main)
        ensure_base_game_dir()

        self.is_running = False
        self.game_process = None
        self.progress_max = 100

        self.config = self.load_config()
        self.build_styles()
        self.build_ui()

    def load_config(self) -> dict:
        default_cfg = {
            "username": "",
            "loader": "Fabric",
            "ram": "4 GB",
        }
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        default_cfg.update({k: v for k, v in data.items() if v is not None})
            except Exception:
                pass
        if default_cfg.get("ram") not in RAM_OPTIONS:
            default_cfg["ram"] = "4 GB"
        if default_cfg.get("loader") not in LOADER_OPTIONS:
            default_cfg["loader"] = "Fabric"
        return default_cfg

    def save_config(self):
        ensure_base_game_dir()
        loader = self.loader_var.get()
        if loader not in LOADER_OPTIONS:
            loader = "Fabric"
        ram = self.ram_var.get() or "4 GB"
        if ram not in RAM_OPTIONS:
            ram = "4 GB"

        data = {
            "username": self.username_var.get().strip() or "",
            "loader": loader,
            "ram": ram,
        }
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def update_path_label(self):
        loader = self.loader_var.get()
        inst_dir = get_instance_dir(loader)
        self.path_var.set(f"Klasör: {inst_dir}")

    def build_styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")

        style.configure(
            "Dark.Horizontal.TProgressbar",
            troughcolor=self.bg_input,
            background=self.accent_red,
            bordercolor=self.border_red,
            lightcolor=self.accent_red,
            darkcolor=self.accent_red,
            thickness=12,
        )

        style.configure(
            "Red.TCombobox",
            fieldbackground=self.bg_input,
            background="#2d1d22",
            foreground=self.fg_text,
            selectbackground=self.accent_red,
            selectforeground=self.fg_text,
            arrowcolor=self.fg_text,
            bordercolor=self.border_red,
            lightcolor=self.border_red,
            darkcolor=self.border_red,
            padding=4,
        )
        style.map(
            "Red.TCombobox",
            fieldbackground=[("readonly", self.bg_input), ("disabled", "#171214")],
            foreground=[("readonly", self.fg_text), ("disabled", self.fg_muted)],
            background=[("readonly", "#2d1d22"), ("active", "#3b232a")],
        )

        self.root.option_add("*TCombobox*Listbox.background", self.bg_input)
        self.root.option_add("*TCombobox*Listbox.foreground", self.fg_text)
        self.root.option_add("*TCombobox*Listbox.selectBackground", self.accent_red)
        self.root.option_add("*TCombobox*Listbox.selectForeground", self.fg_text)

    def build_ui(self):
        header = tk.Frame(self.root, bg=self.bg_card, highlightbackground=self.border_red, highlightthickness=1)
        header.pack(fill="x", padx=18, pady=(16, 10))

        tk.Label(
            header,
            text="R4TKIN LAUNCHER",
            font=("Segoe UI", 16, "bold"),
            bg=self.bg_card,
            fg=self.fg_text,
        ).pack(anchor="w", padx=16, pady=(10, 0))

        tk.Label(
            header,
            text=f"Minecraft {MC_VERSION}  •  Fabric, Vanilla & Forge  •  Arka Plan Kurulum",
            font=("Segoe UI", 9),
            bg=self.bg_card,
            fg=self.fg_muted,
        ).pack(anchor="w", padx=16, pady=(0, 10))

        card = tk.Frame(self.root, bg=self.bg_card, highlightbackground=self.border_red, highlightthickness=1)
        card.pack(fill="x", padx=18, pady=6)

        tk.Label(
            card,
            text="KULLANICI ADI",
            font=("Segoe UI", 8, "bold"),
            bg=self.bg_card,
            fg=self.fg_muted,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(12, 4))

        self.username_var = tk.StringVar(value=self.config["username"])
        username_entry = tk.Entry(
            card,
            textvariable=self.username_var,
            font=("Segoe UI", 10),
            bg=self.bg_input,
            fg=self.fg_text,
            insertbackground=self.fg_text,
            relief="flat",
            highlightthickness=1,
            highlightbackground=self.border_red,
            highlightcolor=self.accent_red,
        )
        username_entry.grid(row=1, column=0, columnspan=2, sticky="ew", padx=16, ipady=6)

        tk.Label(
            card,
            text=f"MOD YÜKLEYİCİ ({MC_VERSION})",
            font=("Segoe UI", 8, "bold"),
            bg=self.bg_card,
            fg=self.fg_muted,
        ).grid(row=2, column=0, sticky="w", padx=(16, 8), pady=(12, 6))

        tk.Label(
            card,
            text="RAM",
            font=("Segoe UI", 8, "bold"),
            bg=self.bg_card,
            fg=self.fg_muted,
        ).grid(row=2, column=1, sticky="w", padx=(8, 16), pady=(12, 6))

        self.loader_var = tk.StringVar(value=self.config["loader"])
        loader_frame = tk.Frame(card, bg=self.bg_card)
        loader_frame.grid(row=3, column=0, sticky="w", padx=(16, 8), pady=(0, 14))

        for mode in LOADER_OPTIONS:
            rb = tk.Radiobutton(
                loader_frame,
                text=mode,
                variable=self.loader_var,
                value=mode,
                font=("Segoe UI", 10, "bold"),
                bg=self.bg_card,
                fg=self.fg_text,
                selectcolor=self.bg_input,
                activebackground=self.bg_card,
                activeforeground=self.fg_text,
                highlightthickness=0,
                bd=0,
                command=self.update_path_label,
            )
            rb.pack(side="left", padx=(0, 14))

        self.ram_var = tk.StringVar(value=self.config["ram"])
        self.ram_box = ttk.Combobox(
            card,
            style="Red.TCombobox",
            textvariable=self.ram_var,
            values=RAM_OPTIONS,
            state="readonly",
            font=("Segoe UI", 9, "bold"),
            width=9,
        )
        self.ram_box.grid(row=3, column=1, sticky="e", padx=(8, 16), pady=(0, 14))

        card.columnconfigure(0, weight=1)
        card.columnconfigure(1, weight=0)

        status_frame = tk.Frame(self.root, bg=self.bg_card, highlightbackground=self.border_red, highlightthickness=1)
        status_frame.pack(fill="x", padx=18, pady=6)

        self.status_var = tk.StringVar(value="Hazır")
        tk.Label(
            status_frame,
            textvariable=self.status_var,
            font=("Segoe UI", 9),
            bg=self.bg_card,
            fg=self.fg_muted,
            anchor="w",
        ).pack(fill="x", padx=14, pady=(10, 6))

        self.progress = ttk.Progressbar(
            status_frame,
            style="Dark.Horizontal.TProgressbar",
            orient="horizontal",
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progress.pack(fill="x", padx=14, pady=(0, 12))

        self.play_btn = tk.Button(
            self.root,
            text="OYUNU BAŞLAT",
            font=("Segoe UI", 11, "bold"),
            bg=self.accent_red,
            fg=self.fg_text,
            activebackground=self.accent_hover,
            activeforeground=self.fg_text,
            relief="flat",
            bd=0,
            cursor="hand2",
            command=self.on_play_click,
        )
        self.play_btn.pack(fill="x", padx=18, pady=(10, 8), ipady=10)
        self.play_btn.bind("<Enter>", lambda e: self.play_btn.configure(bg=self.accent_hover) if self.play_btn["state"] == "normal" else None)
        self.play_btn.bind("<Leave>", lambda e: self.play_btn.configure(bg=self.accent_red) if self.play_btn["state"] == "normal" else None)

        self.path_var = tk.StringVar(value="")
        self.update_path_label()
        tk.Label(
            self.root,
            textvariable=self.path_var,
            font=("Consolas", 8),
            bg=self.bg_main,
            fg=self.fg_muted,
        ).pack(pady=(0, 8))

    def set_status(self, text: str):
        self.root.after(0, lambda: self.status_var.set(text))

    def set_progress_max(self, value: int):
        def _update():
            try:
                val = int(value)
            except (TypeError, ValueError):
                val = 100
            self.progress_max = max(1, val)
            self.progress.configure(maximum=self.progress_max, value=0)
        self.root.after(0, _update)

    def set_progress_val(self, value: int):
        def _update():
            try:
                val = int(value)
            except (TypeError, ValueError):
                return
            self.progress.configure(value=min(max(0, val), self.progress_max))
        self.root.after(0, _update)

    def cb_set_status(self, text):
        if text is not None and str(text).strip():
            self.set_status(str(text))

    def cb_set_max(self, value):
        if value is not None:
            self.set_progress_max(value)

    def cb_set_progress(self, value):
        if value is not None:
            self.set_progress_val(value)

    def parse_ram_gb(self) -> int:
        raw = self.ram_var.get().replace("GB", "").strip()
        try:
            val = int(raw)
            return val if val >= 1 else 4
        except ValueError:
            return 4

    def on_play_click(self):
        if self.is_running:
            return

        username = self.username_var.get().strip()
        if not username:
            messagebox.showwarning("Uyarı", "Lütfen bir kullanıcı adı gir.")
            return

        loader = self.loader_var.get()
        if loader not in LOADER_OPTIONS:
            loader = "Fabric"
            self.loader_var.set(loader)

        ram_gb = self.parse_ram_gb()
        self.save_config()
        self.update_path_label()

        self.is_running = True
        self.play_btn.configure(state="disabled", bg="#4a161c", text="OYUNU BAŞLAT")
        self.ram_box.configure(state="disabled")
        self.progress.configure(value=0)

        threading.Thread(
            target=self.install_and_launch,
            args=(username, loader, ram_gb),
            daemon=True,
        ).start()

    def resolve_launch_version(self, loader: str) -> str:
        callbacks = {
            "setStatus": self.cb_set_status,
            "setProgress": self.cb_set_progress,
            "setMax": self.cb_set_max,
        }

        before_versions = get_installed_versions()

        self.set_status(f"Minecraft {MC_VERSION} temel dosyaları kontrol ediliyor...")
        mll.install.install_minecraft_version(MC_VERSION, GAME_DIR, callback=callbacks)

        if loader == "Vanilla":
            if MC_VERSION in get_installed_versions():
                return MC_VERSION
            raise RuntimeError(f"Vanilla {MC_VERSION} sürümü bulunamadı.")

        if loader == "Fabric":
            self.set_status(f"Fabric ({MC_VERSION}) kuruluyor...")
            mll.fabric.install_fabric(MC_VERSION, GAME_DIR, callback=callbacks)
        elif loader == "Forge":
            self.set_status(f"Forge ({MC_VERSION}) sürümü bulunuyor...")
            forge_version = mll.forge.find_forge_version(MC_VERSION)
            if not forge_version:
                raise RuntimeError(f"Minecraft {MC_VERSION} için Forge sürümü bulunamadı.")
            self.set_status(f"Forge {forge_version} kuruluyor...")
            mll.forge.install_forge_version(forge_version, GAME_DIR, callback=callbacks)
        else:
            raise ValueError(f"Desteklenmeyen mod yükleyici: {loader}")

        after_versions = get_installed_versions()
        key = loader.lower()
        added = [v for v in (after_versions - before_versions) if key in v.lower()]
        if added:
            return sorted(added, reverse=True)[0]

        found = find_loader_profile(loader)
        if found:
            return found

        raise RuntimeError(f"{loader} ({MC_VERSION}) profili oluşturulamadı.")

    def _watch_minecraft_window(self, proc: subprocess.Popen):
        """Pencere açılmadıysa 'Minecraft Açılıyor', açılınca 'Minecraft Başlatıldı' yazar."""
        while proc.poll() is None:
            if is_minecraft_window_open(proc.pid):
                self.set_status("Minecraft Başlatıldı")
            else:
                self.set_status("Minecraft Açılıyor")
            time.sleep(0.35)

        self.set_status("Hazır")

    def install_and_launch(self, username: str, loader: str, ram_gb: int):
        try:
            instance_dir = prepare_instance_dir(loader)
            launch_version = self.resolve_launch_version(loader)

            vdata = read_version_json(launch_version)
            if not isinstance(vdata, dict):
                raise RuntimeError(f"Sürüm JSON dosyası bulunamadı: {launch_version}")

            java_exe = ensure_java_17(
                vdata,
                {
                    "setStatus": self.cb_set_status,
                    "setProgress": self.cb_set_progress,
                    "setMax": self.cb_set_max,
                },
            )

            self.set_status(f"{launch_version} başlatma komutu hazırlanıyor...")
            options = {
                "username": username,
                "uuid": offline_uuid(username),
                "token": "0",
                "gameDirectory": instance_dir,
                "jvmArguments": ["-Xms1G", f"-Xmx{ram_gb}G"],
                "launcherName": "R4tkinLauncher",
                "launcherVersion": MC_VERSION,
            }
            if java_exe:
                options["executablePath"] = java_exe

            cmd = mll.command.get_minecraft_command(launch_version, GAME_DIR, options)
            if not isinstance(cmd, (list, tuple)) or not cmd:
                raise RuntimeError("Başlatma komutu boş döndü.")

            self.set_status("Minecraft Açılıyor")

            proc = _orig_popen(
                cmd,
                cwd=instance_dir,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **get_hidden_kwargs(),
            )
            self.game_process = proc

            self._watch_minecraft_window(proc)

        except Exception as exc:
            tb_last = "".join(traceback.format_exc().splitlines()[-5:])
            err_msg = f"{exc}\n\nDetay:\n{tb_last}"
            self.set_status("Hata oluştu!")
            self.root.after(
                0,
                lambda msg=err_msg: messagebox.showerror("Başlatma Hatası", f"İşlem sırasında hata oluştu:\n\n{msg}"),
            )
        finally:
            self.is_running = False
            self.game_process = None
            self.root.after(
                0,
                lambda: (
                    self.play_btn.configure(state="normal", bg=self.accent_red, text="OYUNU BAŞLAT"),
                    self.ram_box.configure(state="readonly"),
                ),
            )


if __name__ == "__main__":
    app_root = tk.Tk()
    R4tkin1204Launcher(app_root)
    app_root.mainloop()