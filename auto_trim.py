import os
import sys
import time
import re
import json
import shutil
import threading
import subprocess
import ctypes
import tkinter as tk
from tkinter import messagebox, filedialog, ttk

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = None
    np = None

if os.name == "nt":
    hwnd = ctypes.windll.kernel32.GetConsoleWindow()
    if hwnd != 0:
        ctypes.windll.user32.ShowWindow(hwnd, 0)
    STARTUP_FLAGS = subprocess.CREATE_NO_WINDOW
else:
    STARTUP_FLAGS = 0

def get_resource_path(relative_path):
    return os.path.join(get_app_dir(), relative_path)
    base_dir = os.path.dirname(os.path.abspath(__file__)) if '__file__' in globals() else os.getcwd()
    return os.path.join(base_dir, relative_path)

def get_app_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__)) if '__file__' in globals() else os.getcwd()

CONFIG_PATH = os.path.join(get_app_dir(), "auto_trim_config.json")
TESSERACT_CMD = get_resource_path(os.path.join("Tesseract-OCR", "tesseract.exe"))
TESSDATA_DIR = os.path.join(os.path.dirname(TESSERACT_CMD), "tessdata")

FFMPEG_BIN = get_resource_path("ffmpeg.exe")
if not os.path.exists(FFMPEG_BIN):
    FFMPEG_BIN = "ffmpeg"

SCAN_DURATION_SEC = 180
CREDITS_SCAN_PERCENT = 0.12
CREDITS_SCAN_MIN_SEC = 55.0
CREDITS_SCAN_MAX_SEC = 240.0
FINAL_OUTPUT = "final_movie.mp4"
RESOLUTION_OPTIONS = {
    "1080p (Подходит для телевизоров)": "1080",
    "720p (Подходит для планшетов)": "720"
}

QUALITY_OPTIONS = {
    "Без сжатия": ("17", "192k"),
    "Нормальное": ("22", "128k"),
    "Максимальное": ("28", "96k")
}

SPEED_OPTIONS = {
    "Быстро": "veryfast",
    "Нормально": "medium",
    "Медленно": "slow",
    "Очень медленно (меньше размер файла)": "veryslow"
}

DEFAULT_CONFIG = {
    "resolution": "720p (Подходит для планшетов)",
    "quality": "Максимальное",
    "speed": "Быстро",
    "credits_offset": "0.5",
    "custom_keywords": []
}

def load_config():
    cfg = DEFAULT_CONFIG.copy()
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                if isinstance(data.get("custom_keywords"), list):
                    cfg["custom_keywords"] = [str(w).strip().lower() for w in data["custom_keywords"] if str(w).strip()]
                if data.get("resolution") in RESOLUTION_OPTIONS:
                    cfg["resolution"] = data["resolution"]
                if data.get("quality") in QUALITY_OPTIONS:
                    cfg["quality"] = data["quality"]
                if data.get("speed") in SPEED_OPTIONS:
                    cfg["speed"] = data["speed"]
                if "credits_offset" in data:
                    cfg["credits_offset"] = str(data["credits_offset"])
        except Exception:
            pass
    return cfg

def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

saved_cfg = load_config()
CREDITS_KEYWORDS = [
    "в ролях", "озвучивал", "дублировал", "дубляж",
    "режисс", "продюсер", "сценари", "редактор", "оператор",
    "композитор", "художн", "монтаж", "аниматор", "анимаци",
    "визуальн", "концепт", "постановщик", "директор", "координатор",
    "перевод", "текст читал", "производство", "по заказу", "студия",
    "благодарност", "конец серии",
    "directed by", "produced by", "written by", "cast", "starring",
    "executive producer", "music by", "edited by", "animation", "credits"
]
for cw in saved_cfg["custom_keywords"]:
    if cw not in CREDITS_KEYWORDS:
        CREDITS_KEYWORDS.append(cw)

root = tk.Tk()
root.title("Автоматическое удаление заставки и титров")
root.geometry("940x455")
root.resizable(False, False)

chosen_file_path = ""
chosen_dir_path = os.getcwd()
chosen_out_dir_path = ""

intro_state = {
    "start_set": False,
    "start_sec": 0.0,
    "start_frame": None,
    "end_set": False,
    "end_sec": 0.0,
    "end_frame": None
}

def open_intro_picker(video_path, init_state=None, window_title="Выбор границ заставки"):
    if cv2 is None:
        messagebox.showerror("Ошибка", "Не установлена библиотека OpenCV!\nВыполните: pip install opencv-python")
        return None

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        messagebox.showerror("Ошибка", "Не удалось открыть видеофайл для предпросмотра!")
        return None

    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    total_sec = total_frames / fps if fps > 0 else 240.0
    max_scan_sec = min(total_sec, 300.0)
    st = init_state or {}
    init_start_set = bool(st.get("start_set", False))
    init_start_sec = float(st.get("start_sec", 0.0)) if init_start_set else 0.0
    init_start_frame = st.get("start_frame").copy() if (init_start_set and st.get("start_frame") is not None) else None

    init_end_set = bool(st.get("end_set", False))
    init_end_sec = float(st.get("end_sec", 0.0)) if init_end_set else 0.0
    init_end_frame = st.get("end_frame").copy() if (init_end_set and st.get("end_frame") is not None) else None

    picker = tk.Toplevel(root)
    picker.title(window_title)
    picker.geometry("690x665")
    picker.resizable(False, False)
    picker.grab_set()

    cur_time = tk.DoubleVar(value=init_end_sec if init_end_set else 0.0)
    mark_start = tk.DoubleVar(value=init_start_sec)
    mark_end = tk.DoubleVar(value=init_end_sec)

    start_fixed = {"val": init_start_set}
    end_fixed = {"val": init_end_set}
    confirmed = {"ok": False}

    current_frame = {"img": None}
    marked_start_frame = {"img": init_start_frame}
    marked_end_frame = {"img": init_end_frame}

    lbl_video = tk.Label(picker, bg="black", width=640, height=360)
    lbl_video.pack(pady=(10, 5))

    lbl_time = tk.Label(picker, text="Текущее время: 0.0 сек", font=("Arial", 11, "bold"))
    lbl_time.pack()

    def show_frame(sec_val):
        sec_val = max(0.0, min(max_scan_sec, round(sec_val, 1)))
        cur_time.set(sec_val)
        lbl_time.config(text=f"Текущее время: {sec_val:.1f} сек")
        cap.set(cv2.CAP_PROP_POS_MSEC, sec_val * 1000.0)
        ret, frame = cap.read()
        if ret and frame is not None:
            current_frame["img"] = frame.copy()
            resized = cv2.resize(frame, (640, 360))
            ok, buf = cv2.imencode(".png", resized)
            if ok:
                img = tk.PhotoImage(data=buf.tobytes())
                lbl_video.config(image=img)
                lbl_video.image = img
    def on_slider(val):
        show_frame(float(val))

    slider = tk.Scale(
        picker, from_=0.0, to=max_scan_sec, resolution=0.1,
        orient="horizontal", length=630, showvalue=False, command=on_slider
    )
    slider.pack(pady=5)

    nav_frame = tk.Frame(picker)
    nav_frame.pack(pady=4)

    def step_time(delta):
        new_t = round(max(0.0, min(max_scan_sec, cur_time.get() + delta)), 1)
        slider.set(new_t)

    tk.Button(nav_frame, text="« -5.0 с", width=9, command=lambda: step_time(-5.0)).pack(side="left", padx=3)
    tk.Button(nav_frame, text="< -1.0 с", width=9, command=lambda: step_time(-1.0)).pack(side="left", padx=3)
    tk.Button(nav_frame, text="-0.1 с", width=8, font=("Arial", 9, "bold"), command=lambda: step_time(-0.1)).pack(side="left", padx=3)
    tk.Button(nav_frame, text="+0.1 с", width=8, font=("Arial", 9, "bold"), command=lambda: step_time(0.1)).pack(side="left", padx=3)
    tk.Button(nav_frame, text="+1.0 с >", width=9, command=lambda: step_time(1.0)).pack(side="left", padx=3)
    tk.Button(nav_frame, text="+5.0 с »", width=9, command=lambda: step_time(5.0)).pack(side="left", padx=3)

    marks_frame = tk.Frame(picker)
    marks_frame.pack(pady=8)

    lbl_marks = tk.Label(picker, text="", font=("Arial", 9, "bold"), fg="#1565C0", justify="center")
    lbl_marks.pack(pady=(2, 4))

    def update_marks_ui():
        if start_fixed["val"]:
            btn_start_mark.config(text=f"[ ✓ НАЧАЛО: {mark_start.get():.1f} с ]", bg="#F57C00", fg="white")
        else:
            btn_start_mark.config(text="[ Зафиксировать НАЧАЛО заставки ]", bg="#FFF3E0", fg="black")

        if end_fixed["val"]:
            btn_end_mark.config(text=f"[ ✓ КОНЕЦ: {mark_end.get():.1f} с ]", bg="#1976D2", fg="white")
        else:
            btn_end_mark.config(text="[ Зафиксировать КОНЕЦ заставки ]", bg="#E3F2FD", fg="black")

        if start_fixed["val"] and end_fixed["val"]:
            lbl_marks.config(
                text=f"Вырезка середины: с {mark_start.get():.1f} сек по {mark_end.get():.1f} сек (начало и серия склеятся)",
                fg="#2E7D32"
            )
        elif start_fixed["val"] and not end_fixed["val"]:
            lbl_marks.config(
                text=f"Начало зафиксировано ({mark_start.get():.1f} сек). ОБЯЗАТЕЛЬНО зафиксируйте конец заставки!",
                fg="#D84315"
            )
        elif not start_fixed["val"] and end_fixed["val"]:
            lbl_marks.config(
                text=f"Вырезка от начала (0.0 с) до конца заставки ({mark_end.get():.1f} сек)",
                fg="#1565C0"
            )
        else:
            lbl_marks.config(
                text="Зафиксируйте КОНЕЦ заставки (или НАЧАЛО + КОНЕЦ, если заставка не в самом начале)",
                fg="#555555"
            )
    def toggle_start_mark():
        if start_fixed["val"]:
            start_fixed["val"] = False
            mark_start.set(0.0)
            marked_start_frame["img"] = None
        else:
            t = cur_time.get()
            if t <= 0.0:
                messagebox.showwarning("Внимание", "Начало заставки должно быть позже 0.0 сек!\nЕсли заставка идёт с самого начала — фиксируйте только КОНЕЦ.", parent=picker)
                return
            if current_frame["img"] is None:
                messagebox.showwarning("Внимание", "Не удалось считать текущий кадр!", parent=picker)
                return
            if end_fixed["val"] and t >= mark_end.get():
                messagebox.showwarning("Внимание", "Начало заставки должно быть раньше её конца!", parent=picker)
                return
            mark_start.set(t)
            marked_start_frame["img"] = current_frame["img"].copy()
            start_fixed["val"] = True
        update_marks_ui()

    def toggle_end_mark():
        if end_fixed["val"]:
            end_fixed["val"] = False
            mark_end.set(0.0)
            marked_end_frame["img"] = None
        else:
            t = cur_time.get()
            if t <= 0.0:
                messagebox.showwarning("Внимание", "Выберите кадр позже 0.0 сек!", parent=picker)
                return
            if current_frame["img"] is None:
                messagebox.showwarning("Внимание", "Не удалось считать текущий кадр!", parent=picker)
                return
            if start_fixed["val"] and t <= mark_start.get():
                messagebox.showwarning("Внимание", "Конец заставки должен быть позже её начала!", parent=picker)
                return
            mark_end.set(t)
            marked_end_frame["img"] = current_frame["img"].copy()
            end_fixed["val"] = True
        update_marks_ui()

    btn_start_mark = tk.Button(
        marks_frame,
        text="[ Зафиксировать НАЧАЛО заставки ]",
        bg="#FFF3E0", font=("Arial", 9, "bold"), width=31, pady=5,
        command=toggle_start_mark
    )
    btn_start_mark.pack(side="left", padx=6)

    btn_end_mark = tk.Button(
        marks_frame,
        text="[ Зафиксировать КОНЕЦ заставки ]",
        bg="#E3F2FD", font=("Arial", 9, "bold"), width=31, pady=5,
        command=toggle_end_mark
    )
    btn_end_mark.pack(side="left", padx=6)
    def on_done():
        if not end_fixed["val"] or mark_end.get() <= 0.0 or marked_end_frame["img"] is None:
            messagebox.showwarning("Внимание", "Обязательно зафиксируйте КОНЕЦ заставки!", parent=picker)
            return
        if start_fixed["val"] and mark_start.get() >= mark_end.get():
            messagebox.showwarning("Внимание", "Начало заставки должно быть строго раньше конца!", parent=picker)
            return
        confirmed["ok"] = True
        picker.destroy()

    def on_close():
        picker.destroy()

    tk.Button(
        picker, text="ПОДТВЕРДИТЬ", bg="#4CAF50", fg="white",
        font=("Arial", 12, "bold"), command=on_done, width=28, pady=7
    ).pack(pady=(6, 12))
    picker.protocol("WM_DELETE_WINDOW", on_close)

    update_marks_ui()
    start_pos = init_end_sec if init_end_set else (init_start_sec if init_start_set else 0.0)
    slider.set(start_pos)
    show_frame(start_pos)
    root.wait_window(picker)
    cap.release()

    if confirmed["ok"]:
        return {
            "start_set": start_fixed["val"],
            "start_sec": round(mark_start.get(), 2) if start_fixed["val"] else 0.0,
            "start_frame": marked_start_frame["img"] if start_fixed["val"] else None,
            "end_set": True,
            "end_sec": round(mark_end.get(), 2),
            "end_frame": marked_end_frame["img"]
        }
    return None

def select_dir():
    global chosen_dir_path
    dir_path = filedialog.askdirectory(initialdir=chosen_dir_path, title="Выберите папку с сериями")
    if dir_path:
        chosen_dir_path = dir_path
        entry_dir.config(state="normal")
        entry_dir.delete(0, tk.END)
        entry_dir.insert(0, dir_path)
        entry_dir.config(state="readonly")

def select_out_dir():
    global chosen_out_dir_path
    start_dir = chosen_out_dir_path if chosen_out_dir_path else chosen_dir_path
    dir_path = filedialog.askdirectory(initialdir=start_dir, title="Выберите папку для готового файла")
    if dir_path:
        chosen_out_dir_path = dir_path
        entry_out_dir.config(state="normal")
        entry_out_dir.delete(0, tk.END)
        entry_out_dir.insert(0, dir_path)
        entry_out_dir.config(state="readonly")
def update_intro_summary():
    if chosen_file_path and intro_state["end_set"] and intro_state["end_sec"] > 0:
        if intro_state["start_set"]:
            lbl_intro_info.config(
                text=f"Границы заставки: {intro_state['start_sec']:.1f} с — {intro_state['end_sec']:.1f} с (середина)",
                fg="#2E7D32"
            )
        else:
            lbl_intro_info.config(
                text=f"Конец заставки: {intro_state['end_sec']:.1f} сек (обрезка от 0.0 с)",
                fg="#2E7D32"
            )
    else:
        lbl_intro_info.config(text="Границы заставки не заданы (выберите серию)", fg="#757575")

VIDEO_EXTENSIONS = (
    '.mp4', '.mkv', '.avi', '.mov', '.wmv', '.flv', '.webm',
    '.m4v', '.mpg', '.mpeg', '.ts', '.m2ts', '.mts', '.vob',
    '.3gp', '.ogv', '.divx'
)

def select_file():
    global chosen_file_path, intro_state
    patterns = " ".join(f"*{ext}" for ext in VIDEO_EXTENSIONS)
    file_path = filedialog.askopenfilename(
        initialdir=chosen_dir_path,
        title="Выберите серию-эталон для заставки",
        filetypes=[("Видео файлы", patterns), ("Все файлы", "*.*")]
    )
    if file_path:
        res = open_intro_picker(file_path, intro_state if file_path == chosen_file_path else None)
        if res is not None:
            chosen_file_path = file_path
            intro_state = res
            entry_source.config(state="normal")
            entry_source.delete(0, tk.END)
            entry_source.insert(0, os.path.basename(file_path))
            entry_source.config(state="readonly")
            btn_edit_intro.config(state="normal")
            update_intro_summary()

def edit_intro():
    global intro_state
    if chosen_file_path and os.path.exists(chosen_file_path):
        res = open_intro_picker(chosen_file_path, intro_state)
        if res is not None:
            intro_state = res
            update_intro_summary()

def open_help_window():
    help_win = tk.Toplevel(root)
    help_win.title("Справка — Инструкция по работе")
    help_win.geometry("620x610")
    help_win.resizable(False, False)
    help_win.grab_set()

    frame_text = tk.Frame(help_win)
    frame_text.pack(fill="both", expand=True, padx=14, pady=(12, 8))

    scroll = tk.Scrollbar(frame_text)
    scroll.pack(side="right", fill="y")

    txt_help = tk.Text(
        frame_text,
        wrap="word",
        font=("Arial", 10),
        yscrollcommand=scroll.set,
        bg="#FAFAFA",
        padx=10,
        pady=8,
        relief="solid",
        borderwidth=1
    )
    txt_help.pack(side="left", fill="both", expand=True)
    scroll.config(command=txt_help.yview)

    help_content = (
        "КРАТКОЕ РУКОВОДСТВО ПО ПРОГРАММЕ\n\n"
        "1. ПАПКА С СЕРИЯМИ\n"
        "Выберите папку с видеофайлами (поддерживаются MP4, MKV, AVI, MOV и др.). "
        "Серии обрабатываются по алфавиту — рекомендуется нумеровать их как 01, 02, 03...\n\n"
        "2. ВЫРЕЗКА ЗАСТАВКИ\n"
        "• Заставка в начале: выберите серию-эталон, найдите последний кадр заставки "
        "и нажмите «Зафиксировать КОНЕЦ заставки».\n"
        "• Заставка в середине (после вступления): дополнительно зафиксируйте "
        "«НАЧАЛО заставки» — программа вырежет опенинг и склеит вступление с серией.\n"
        "• Смена сезона: если в какой-то серии заставка не найдена, появится окно выбора — "
        "можно пропустить серию или задать новую заставку для одной/всех дальнейших серий.\n\n"
        "3. ВЫРЕЗКА ТИТРОВ\n"
        "• Поиск по словам: программа автоматически находит титры в конце серии по встроенному "
        "словарю («В ролях», «Режиссёр» и др.).\n"
        "• Свои слова: если титры в сериале начинаются с необычного слова, впишите его в поле "
        "«Добавить слово из начала титров» (от 4 букв) и нажмите «Добавить» — оно навсегда "
        "сохранится в настройках программы.\n"
        "• Корректировка границ (сек): сдвигает точку обрезки к началу серии "
        "(проверьте на 2–3 сериях перед запуском всего сезона).\n\n"
        "4. РЕЖИМЫ СОХРАНЕНИЯ\n"
        "• Галочка «Объединить все серии в один фильм» включена — все серии склеиваются "
        "в один файл с плавным затуханием в конце каждой серии.\n"
        "• Галочка снята — каждая серия кодируется в MP4 с исходным именем "
        "и сохраняется отдельно в папку «Готовые видео файлы».\n\n"
        "5. ВОССТАНОВЛЕНИЕ ПОСЛЕ СБОЯ\n"
        "Если программа экстренно закрылась или отключилось питание, уже обработанные серии "
        "сохранятся во временной папке. При повторном запуске с теми же настройками программа "
        "удалит недоделанный фрагмент и предложит продолжить работу с места остановки "
        "(нажатие кнопки «Отменить» полностью очищает временные файлы)."
    )

    txt_help.insert("1.0", help_content)
    txt_help.config(state="disabled")

    tk.Button(
        help_win,
        text="Закрыть",
        bg="#1976D2",
        fg="white",
        font=("Arial", 10, "bold"),
        width=16,
        pady=5,
        command=help_win.destroy
    ).pack(pady=(0, 12))
    
def toggle_trim_mode():
    if var_do_trim.get():
        entry_source.config(state="readonly")
        btn_browse.config(state="normal")
        if chosen_file_path:
            btn_edit_intro.config(state="normal")
        lbl_intro_info.config(state="normal")
        chk_keep_first_intro.config(state="normal")
    else:
        entry_source.config(state="disabled")
        btn_browse.config(state="disabled")
        btn_edit_intro.config(state="disabled")
        lbl_intro_info.config(state="disabled")
        chk_keep_first_intro.config(state="disabled")

def toggle_credits_mode():
    state = "normal" if var_cut_credits.get() else "disabled"
    lbl_credits_info.config(state=state)
    lbl_credits_offset.config(state=state)
    entry_credits_offset.config(state=state)
    lbl_add_kw.config(state=state)
    entry_new_kw.config(state=state)
    btn_add_kw.config(state=state)
    lbl_kw_status.config(state=state)

def toggle_concat_mode():
    if var_concat.get():
        entry_out_name.config(state="normal")
    else:
        entry_out_name.config(state="disabled")

main_columns = tk.Frame(root)
main_columns.pack(fill="both", expand=True, padx=16, pady=(12, 8))
main_columns.columnconfigure(0, weight=1, uniform="cols")
main_columns.columnconfigure(1, weight=1, uniform="cols")

left_col = tk.Frame(main_columns)
left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

right_col = tk.Frame(main_columns)
right_col.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

frame_dir = tk.LabelFrame(left_col, text=" Папка с сериями ", padx=12, pady=8, font=("Arial", 10, "bold"))
frame_dir.pack(fill="x", pady=(0, 6))
frame_dir.columnconfigure(1, weight=1)

tk.Label(frame_dir, text="Папка с видео:", font=("Arial", 10)).grid(row=0, column=0, sticky="w")
entry_dir = tk.Entry(frame_dir, font=("Arial", 10))
entry_dir.config(state="readonly")
entry_dir.grid(row=0, column=1, sticky="ew", padx=8, pady=4)

btn_browse_dir = tk.Button(frame_dir, text="Обзор папки...", command=select_dir, width=12, font=("Arial", 10))
btn_browse_dir.grid(row=0, column=2, pady=4)

var_do_trim = tk.BooleanVar(value=True)
chk_do_trim = tk.Checkbutton(left_col, text="Вырезать заставку", variable=var_do_trim, font=("Arial", 11, "bold"), command=toggle_trim_mode)
chk_do_trim.pack(anchor="w", padx=4, pady=(2, 2))

frame_intro = tk.LabelFrame(left_col, text=" Эталон заставки ", padx=12, pady=8, font=("Arial", 10, "bold"))
frame_intro.pack(fill="x", pady=(0, 6))
frame_intro.columnconfigure(1, weight=1)

tk.Label(frame_intro, text="Серия-источник:", font=("Arial", 10)).grid(row=0, column=0, sticky="w")
entry_source = tk.Entry(frame_intro, font=("Arial", 10))
entry_source.config(state="readonly")
entry_source.grid(row=0, column=1, sticky="ew", padx=8, pady=4)

btn_browse = tk.Button(frame_intro, text="Обзор файла...", command=select_file, width=12, font=("Arial", 10))
btn_browse.grid(row=0, column=2, pady=4)

row_intro_status = tk.Frame(frame_intro)
row_intro_status.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 2))

lbl_intro_info = tk.Label(row_intro_status, text="Границы заставки не заданы (выберите серию)", font=("Arial", 9, "bold"), fg="#757575")
lbl_intro_info.pack(side="left")

btn_edit_intro = tk.Button(row_intro_status, text="Изменить кадры", command=edit_intro, font=("Arial", 9), state="disabled")
btn_edit_intro.pack(side="left", padx=10)

var_keep_first_intro = tk.BooleanVar(value=False)
chk_keep_first_intro = tk.Checkbutton(
    frame_intro,
    text="Оставить заставку первой серии",
    variable=var_keep_first_intro,
    font=("Arial", 10)
)
chk_keep_first_intro.grid(row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))
var_cut_credits = tk.BooleanVar(value=True)
chk_cut_credits = tk.Checkbutton(left_col, text="Вырезать титры", variable=var_cut_credits, font=("Arial", 11, "bold"), command=toggle_credits_mode)
chk_cut_credits.pack(anchor="w", padx=4, pady=(4, 2))

frame_ops = tk.LabelFrame(left_col, text=" Настройки видео ", padx=12, pady=8, font=("Arial", 10, "bold"))
frame_ops.pack(fill="x", pady=(0, 4))

lbl_credits_info = tk.Label(
    frame_ops,
    text="Титры находятся по ключевым словам («В ролях», «Режиссёр» и др.)",
    font=("Arial", 9, "italic"),
    fg="#555555"
)
lbl_credits_info.pack(anchor="w")

row_offset = tk.Frame(frame_ops)
row_offset.pack(anchor="w", pady=(6, 0))

lbl_credits_offset = tk.Label(row_offset, text="Корректировка границ титров (сек)*:", font=("Arial", 10))
lbl_credits_offset.pack(side="left")

entry_credits_offset = tk.Entry(row_offset, width=15, font=("Arial", 10))
entry_credits_offset.insert(0, saved_cfg["credits_offset"])
entry_credits_offset.pack(side="left", padx=10)
row_add_kw = tk.Frame(frame_ops)
row_add_kw.pack(fill="x", pady=(8, 0))

lbl_add_kw = tk.Label(row_add_kw, text="Добавить слово из начала титров**:", font=("Arial", 9))
lbl_add_kw.pack(side="left")

entry_new_kw = tk.Entry(row_add_kw, width=14, font=("Arial", 9))
entry_new_kw.pack(side="left", padx=(6, 4), fill="x", expand=True)

def on_add_keyword():
    raw_word = entry_new_kw.get().strip().lower()
    if len(raw_word) < 4:
        lbl_kw_status.config(text="Введите слово минимум из 4 букв", fg="#D84315")
        return
    if any(raw_word == kw or kw in raw_word for kw in CREDITS_KEYWORDS):
        lbl_kw_status.config(text="Данное слово уже есть в словаре программы", fg="#E65100")
        return

    CREDITS_KEYWORDS.append(raw_word)
    saved_cfg["custom_keywords"].append(raw_word)
    save_config({
        "resolution": combo_resolution.get(),
        "quality": combo_quality.get(),
        "speed": combo_speed.get(),
        "credits_offset": entry_credits_offset.get().strip().replace(",", "."),
        "custom_keywords": saved_cfg["custom_keywords"]
    })
    entry_new_kw.delete(0, tk.END)
    lbl_kw_status.config(text=f"Добавлено: «{raw_word}»", fg="#2E7D32")

btn_add_kw = tk.Button(row_add_kw, text="Добавить", font=("Arial", 9, "bold"), command=on_add_keyword, padx=8)
btn_add_kw.pack(side="right")

lbl_kw_status = tk.Label(frame_ops, text="", font=("Arial", 8, "bold"))
lbl_kw_status.pack(anchor="w", pady=(2, 0))
var_concat = tk.BooleanVar(value=True)
chk_concat = tk.Checkbutton(right_col, text="Объединить все серии в один фильм (.mp4)", variable=var_concat, font=("Arial", 11, "bold"), command=toggle_concat_mode)
chk_concat.pack(anchor="w", padx=4, pady=(0, 4))

frame_out = tk.LabelFrame(right_col, text=" Готовый файл ", padx=12, pady=10, font=("Arial", 10, "bold"))
frame_out.pack(fill="x", pady=(0, 12))

row_encode_opts = tk.Frame(frame_out)
row_encode_opts.pack(fill="x", pady=(0, 10))
row_encode_opts.columnconfigure(0, weight=4)
row_encode_opts.columnconfigure(1, weight=3)
row_encode_opts.columnconfigure(2, weight=3)

col_res = tk.Frame(row_encode_opts)
col_res.grid(row=0, column=0, sticky="ew", padx=(0, 6))
tk.Label(col_res, text="Разрешение видео:", font=("Arial", 9, "bold")).pack(anchor="w")
combo_resolution = ttk.Combobox(col_res, values=list(RESOLUTION_OPTIONS.keys()), state="readonly", font=("Arial", 9))
combo_resolution.set(saved_cfg["resolution"])
combo_resolution.pack(fill="x", pady=(2, 0))

col_qual = tk.Frame(row_encode_opts)
col_qual.grid(row=0, column=1, sticky="ew", padx=6)
tk.Label(col_qual, text="Сжатие:", font=("Arial", 9, "bold")).pack(anchor="w")
combo_quality = ttk.Combobox(col_qual, values=list(QUALITY_OPTIONS.keys()), state="readonly", font=("Arial", 9))
combo_quality.set(saved_cfg["quality"])
combo_quality.pack(fill="x", pady=(2, 0))

col_speed = tk.Frame(row_encode_opts)
col_speed.grid(row=0, column=2, sticky="ew", padx=(6, 0))
tk.Label(col_speed, text="Скорость обработки:", font=("Arial", 9, "bold")).pack(anchor="w")
combo_speed = ttk.Combobox(col_speed, values=list(SPEED_OPTIONS.keys()), state="readonly", font=("Arial", 9))
combo_speed.set(saved_cfg["speed"])
combo_speed.pack(fill="x", pady=(2, 0))

row_out_dir = tk.Frame(frame_out)
row_out_dir.pack(fill="x", pady=(2, 0))

tk.Label(row_out_dir, text="Итоговый файл поместить в:", font=("Arial", 10)).pack(side="left")

btn_browse_out_dir = tk.Button(row_out_dir, text="Обзор папки...", command=select_out_dir, padx=8, font=("Arial", 10))
btn_browse_out_dir.pack(side="right")

entry_out_dir = tk.Entry(row_out_dir, font=("Arial", 10))
entry_out_dir.config(state="readonly")
entry_out_dir.pack(side="left", padx=(6, 6), fill="x", expand=True)

row_out_name = tk.Frame(frame_out)
row_out_name.pack(fill="x", pady=(8, 0))

tk.Label(row_out_name, text="Имя готового файла:", font=("Arial", 10)).pack(side="left")
entry_out_name = tk.Entry(row_out_name, font=("Arial", 10))
entry_out_name.insert(0, "Финальный результат")
entry_out_name.pack(side="left", padx=(48, 0), fill="x", expand=True)

lbl_offset_footnote = tk.Label(
    frame_out,
    text="* Перед обработкой всех серий протестируйте программу на двух-трёх сериях и откорректируйте границы титров (укажите, на сколько сдвинуть границу обрезки титров к началу серии).\n"
         "** Указывайте уникальное слово или корень слова длиной от 4 букв, которое появляется только в титрах (например: «дублирован», «субтитры»).",
    font= ("Arial", 9, "italic"),
    fg="#555555",
    wraplength=415,
    justify="left"
)
lbl_offset_footnote.pack(anchor="w", pady=(10, 0))

final_output_filename = "Финальный результат.mp4"
do_trim = True

keep_first_intro = False
cut_credits = True
credits_offset = 0.5
do_concat = True
selected_height = "720"
selected_quality = "28"
selected_audio_bitrate = "96k"
selected_speed = "veryfast"

def build_frame_ref(frame_bgr):
    if frame_bgr is None:
        return None
    ref_320 = cv2.resize(frame_bgr, (320, 180))
    gray_ref = cv2.cvtColor(ref_320, cv2.COLOR_BGR2GRAY)
    base_tpl = gray_ref[25:145, 45:275]

    hsv_ref = cv2.cvtColor(ref_320[15:155, 25:295], cv2.COLOR_BGR2HSV)
    hist_ref = cv2.calcHist(list((hsv_ref,)), list((0, 1)), None, list((24, 24)), list((0, 180, 0, 256)))
    cv2.normalize(hist_ref, hist_ref, 0, 1, cv2.NORM_MINMAX)

    base_h, base_w = base_tpl.shape[:2]
    scales = [0.85, 0.92, 1.0, 1.08, 1.15]
    scaled_templates = []
    for s in scales:
        nw, nh = int(base_w * s), int(base_h * s)
        if nw < 320 and nh < 180:
            scaled_templates.append(cv2.resize(base_tpl, (nw, nh)))

    return {"templates": scaled_templates, "hist": hist_ref}

def get_video_duration(video_path):
    if cv2 is not None:
        cap = cv2.VideoCapture(video_path)
        if cap.isOpened():
            fps = cap.get(cv2.CAP_PROP_FPS)
            frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)
            cap.release()
            if fps and fps > 0 and frames and frames > 0:
                return float(frames / fps)

    proc = subprocess.Popen(
        [FFMPEG_BIN, "-i", video_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=STARTUP_FLAGS
    )
    _, stderr = proc.communicate()
    out = stderr.decode("utf-8", errors="ignore")
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", out)
    if match:
        h, m, s = match.groups()
        return int(h) * 3600 + int(m) * 60 + float(s)
    raise RuntimeError(f"Не удалось определить длительность видеофайла: {os.path.basename(video_path)}")

def start_processing_ui():
    global chosen_dir_path
    chosen_dir_path = os.path.abspath(chosen_dir_path)
    final_dir_path = os.path.abspath(chosen_out_dir_path) if chosen_out_dir_path else chosen_dir_path
    os.makedirs(final_dir_path, exist_ok=True)
    final_output_path = os.path.join(final_dir_path, final_output_filename)
    trimmed_parts_dir = os.path.join(final_dir_path, "Готовые видео файлы") if not do_concat else os.path.join(chosen_dir_path, "trimmed_parts")
    root_list_txt = os.path.join(chosen_dir_path, "list.txt")

    files = sorted([
        f for f in os.listdir(chosen_dir_path)
        if f.lower().endswith(VIDEO_EXTENSIONS) and os.path.abspath(os.path.join(chosen_dir_path, f)) != final_output_path
    ])

    if not files:
        messagebox.showerror("Ошибка", f"Видеофайлы в папке:\n{chosen_dir_path}\nне найдены!")
        return
    resume_mode = False
    state_file = os.path.join(trimmed_parts_dir, "resume_state.json")
    current_signature = {
        "files": files,
        "height": selected_height,
        "quality": selected_quality,
        "speed": selected_speed,
        "do_concat": do_concat
    }

    if os.path.exists(trimmed_parts_dir):
        # Удаляем все недоделанные .tmp и куски _a/_b
        for fn in os.listdir(trimmed_parts_dir):
            if fn.endswith(".tmp") or "_a.mp4" in fn or "_b.mp4" in fn or fn.endswith("_parts.txt"):
                try:
                    os.remove(os.path.join(trimmed_parts_dir, fn))
                except Exception:
                    pass

        saved_sig = None
        if os.path.exists(state_file):
            try:
                with open(state_file, "r", encoding="utf-8") as sf:
                    saved_sig = json.load(sf)
            except Exception:
                pass

        existing_mp4 = [f for f in os.listdir(trimmed_parts_dir) if f.lower().endswith(".mp4")]
        if existing_mp4 and saved_sig == current_signature:
            ans = messagebox.askyesnocancel(
                "Найдена незавершённая обработка",
                f"В папке найдено готовых серий: {len(existing_mp4)} из {len(files)}.\n\n"
                "• Да — продолжить с места остановки\n"
                "• Нет — удалить старые файлы и начать заново\n"
                "• Отмена — вернуться в меню"
            )
            if ans is None:
                return
            elif ans is True:
                resume_mode = True
            else:
                shutil.rmtree(trimmed_parts_dir, ignore_errors=True)
        elif existing_mp4:
            # Настройки изменились — чистим старый кэш
            shutil.rmtree(trimmed_parts_dir, ignore_errors=True)
            
    for widget in root.winfo_children():
        widget.destroy()

    root.title("Обработка видео")
    root.geometry("580x405")
    root.resizable(False, False)

    lbl_status = tk.Label(root, text="Подготовка к обработке...", font=("Arial", 10, "bold"), anchor="w")
    lbl_status.pack(fill="x", padx=20, pady=(15, 5))

    progress_bar = ttk.Progressbar(root, orient="horizontal", length=540, mode="determinate")
    progress_bar.pack(padx=20, pady=5)
    lbl_eta = tk.Label(root, text="Прошло: 00:00  |  Осталось: расчёт...", font=("Arial", 9), fg="#555555", anchor="w")
    lbl_eta.pack(fill="x", padx=20, pady=(2, 4))

    timer_state = {
        "start_ts": time.time(),
        "skipped_count": 0,
        "eta_base_sec": None,
        "eta_base_ts": None,
        "all_done": False
    }

    def format_duration(sec):
        sec = max(0, int(sec))
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        if h > 0:
            return f"{h:02d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"

    def update_timer_tick():
        if is_finished["val"] or cancel_event.is_set():
            return
        now = time.time()
        elapsed_str = format_duration(now - timer_state["start_ts"])

        if timer_state["all_done"]:
            eta_str = "почти готово..."
        elif timer_state["eta_base_sec"] is not None:
            left = timer_state["eta_base_sec"] - (now - timer_state["eta_base_ts"])
            if left > 0:
                eta_str = f"~{format_duration(left)}"
            else:
                eta_str = "ожидание завершения серии..."
        else:
            eta_str = "расчёт после 1-й серии..."

        lbl_eta.config(text=f"Прошло: {elapsed_str}  |  Осталось: {eta_str}")
        root.after(1000, update_timer_tick)

    root.after(1000, update_timer_tick)

    frame_log = tk.Frame(root)
    frame_log.pack(fill="both", expand=True, padx=20, pady=10)

    scrollbar = tk.Scrollbar(frame_log)
    scrollbar.pack(side="right", fill="y")

    txt_log = tk.Text(frame_log, height=12, font=("Consolas", 9), state="disabled", yscrollcommand=scrollbar.set, bg="#F8F9FA")
    txt_log.pack(side="left", fill="both", expand=True)
    scrollbar.config(command=txt_log.yview)

    cancel_event = threading.Event()
    is_finished = {"val": False}
    active_process = None
    process_lock = threading.Lock()

    active_intro = {
        "start_set": intro_state["start_set"],
        "start_sec": intro_state["start_sec"],
        "start_frame": intro_state["start_frame"],
        "end_set": intro_state["end_set"],
        "end_sec": intro_state["end_sec"],
        "end_frame": intro_state["end_frame"],
        "start_ref": None,
        "end_ref": None
    }

    def refresh_active_refs():
        active_intro["start_ref"] = build_frame_ref(active_intro["start_frame"]) if active_intro["start_set"] else None
        active_intro["end_ref"] = build_frame_ref(active_intro["end_frame"]) if active_intro["end_set"] else None
    def log_msg(text, status_text=None):
        def _update():
            if status_text:
                lbl_status.config(text=status_text)
            txt_log.config(state="normal")
            txt_log.insert(tk.END, text + "\n")
            txt_log.see(tk.END)
            txt_log.config(state="disabled")
        root.after(0, _update)

    def set_progress(val, max_val=None):
        if max_val is None and val <= len(files):
            now = time.time()
            newly_done = val - timer_state["skipped_count"]
            remaining = len(files) - val

            if remaining <= 0:
                timer_state["all_done"] = True
            elif newly_done > 0:
                avg_per_ep = (now - timer_state["start_ts"]) / newly_done
                timer_state["eta_base_sec"] = avg_per_ep * remaining
                timer_state["eta_base_ts"] = now

        def _update():
            if max_val is not None:
                progress_bar["maximum"] = max_val
            progress_bar["value"] = val
        root.after(0, _update)

    def cleanup_temp_files(remove_final=False):
        if os.path.exists(root_list_txt):
            try:
                os.remove(root_list_txt)
            except Exception:
                pass
        if os.path.exists(trimmed_parts_dir):
            if do_concat or remove_final:
                try:
                    shutil.rmtree(trimmed_parts_dir)
                except Exception:
                    pass
            else:
                for fn in os.listdir(trimmed_parts_dir):
                    if not fn.lower().endswith(".mp4"):
                        try:
                            os.remove(os.path.join(trimmed_parts_dir, fn))
                        except Exception:
                            pass
        if remove_final and os.path.exists(final_output_path):
            try:
                os.remove(final_output_path)
            except Exception:
                pass
    def run_cmd(cmd, capture_output=False):
        nonlocal active_process
        if cancel_event.is_set():
            raise InterruptedError("Отменено пользователем")
        with process_lock:
            if cancel_event.is_set():
                raise InterruptedError("Отменено пользователем")
            active_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE if capture_output else subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=STARTUP_FLAGS
            )
        stdout, _ = active_process.communicate()
        ret = active_process.returncode
        with process_lock:
            active_process = None
        if cancel_event.is_set():
            raise InterruptedError("Отменено пользователем")
        if ret != 0:
            raise RuntimeError(f"Ошибка команды (код {ret}): {' '.join(cmd[:3])}")
        return stdout.decode("utf-8", errors="ignore").strip() if capture_output else ""

    def iter_frames_ram(video_path, start_sec, duration_sec, fps, width, height):
        nonlocal active_process
        if cancel_event.is_set():
            raise InterruptedError("Отменено пользователем")
        cmd = [
            FFMPEG_BIN, "-v", "error",
            "-ss", f"{start_sec:.2f}",
            "-t", f"{duration_sec:.2f}",
            "-i", video_path,
            "-vf", f"fps={fps},scale={width}:{height}",
            "-f", "rawvideo", "-pix_fmt", "bgr24",
            "pipe:1"
        ]
        with process_lock:
            if cancel_event.is_set():
                raise InterruptedError("Отменено пользователем")
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=STARTUP_FLAGS
            )
            active_process = proc

        frame_size = width * height * 3
        idx = 0
        try:
            while True:
                if cancel_event.is_set():
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    raise InterruptedError("Отменено пользователем")
                raw = proc.stdout.read(frame_size)
                if len(raw) < frame_size:
                    break
                frame = np.frombuffer(raw, dtype=np.uint8).reshape((height, width, 3))
                yield idx, frame
                idx += 1
        finally:
            try:
                proc.stdout.close()
            except Exception:
                pass
            try:
                proc.kill()
                proc.wait()
            except Exception:
                pass
            with process_lock:
                if active_process is proc:
                    active_process = None
    def run_tesseract_ram(img_array):
        nonlocal active_process
        if cancel_event.is_set():
            raise InterruptedError("Отменено пользователем")
        ok, buf = cv2.imencode(".png", img_array)
        if not ok:
            return ""
        cmd = [
            TESSERACT_CMD, "stdin", "stdout",
            "--tessdata-dir", TESSDATA_DIR,
            "-l", "rus+eng", "--psm", "11"
        ]
        with process_lock:
            if cancel_event.is_set():
                raise InterruptedError("Отменено пользователем")
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=STARTUP_FLAGS
            )
            active_process = proc
        try:
            out, _ = proc.communicate(input=buf.tobytes())
        finally:
            with process_lock:
                if active_process is proc:
                    active_process = None
        if cancel_event.is_set():
            raise InterruptedError("Отменено пользователем")
        return out.decode("utf-8", errors="ignore").lower()

    def score_frame_against_ref(fr_gray, hist_fr, ref_obj):
        max_tmpl_score = 0.0
        for tpl in ref_obj["templates"]:
            res = cv2.matchTemplate(fr_gray, tpl, cv2.TM_CCOEFF_NORMED)
            sc = float(np.max(res))
            if sc > max_tmpl_score:
                max_tmpl_score = sc
        color_score = max(0.0, float(cv2.compareHist(ref_obj["hist"], hist_fr, cv2.HISTCMP_CORREL)))
        combined_score = (0.75 * max_tmpl_score) + (0.25 * color_score)
        return combined_score, max_tmpl_score

    def find_intro_bounds_by_frames(video_path):
        has_start = active_intro["start_set"] and active_intro["start_ref"] is not None
        end_ref = active_intro["end_ref"]
        start_ref = active_intro["start_ref"]

        if end_ref is None:
            return None, None, 0.0

        cmd = [
            FFMPEG_BIN, "-v", "error",
            "-ss", "0", "-t", str(SCAN_DURATION_SEC),
            "-i", video_path,
            "-vf", "fps=10,scale=320:180",
            "-f", "rawvideo", "-pix_fmt", "bgr24",
            "pipe:1"
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=STARTUP_FLAGS)
        frame_size = 320 * 180 * 3

        first_start_sec = None
        last_end_sec = None
        best_start_score = 0.0
        best_end_score = 0.0
        idx_f = 0
        try:
            while True:
                if cancel_event.is_set():
                    proc.kill()
                    raise InterruptedError("Отменено пользователем")
                raw = proc.stdout.read(frame_size)
                if len(raw) < frame_size:
                    break
                cur_sec = idx_f / 10.0
                fr_bgr = np.frombuffer(raw, dtype=np.uint8).reshape((180, 320, 3))
                fr_gray = cv2.cvtColor(fr_bgr, cv2.COLOR_BGR2GRAY)

                hsv_fr = cv2.cvtColor(fr_bgr[15:155, 25:295], cv2.COLOR_BGR2HSV)
                hist_fr = cv2.calcHist(list((hsv_fr,)), list((0, 1)), None, list((24, 24)), list((0, 180, 0, 256)))
                cv2.normalize(hist_fr, hist_fr, 0, 1, cv2.NORM_MINMAX)

                if has_start:
                    if first_start_sec is None:
                        comb_s, tmpl_s = score_frame_against_ref(fr_gray, hist_fr, start_ref)
                        if comb_s > best_start_score:
                            best_start_score = comb_s
                        if comb_s >= 0.65 and tmpl_s >= 0.55:
                            first_start_sec = cur_sec
                    else:
                        if cur_sec > first_start_sec:
                            comb_e, tmpl_e = score_frame_against_ref(fr_gray, hist_fr, end_ref)
                            if comb_e > best_end_score:
                                best_end_score = comb_e
                            if comb_e >= 0.65 and tmpl_e >= 0.55:
                                last_end_sec = cur_sec
                else:
                    comb_e, tmpl_e = score_frame_against_ref(fr_gray, hist_fr, end_ref)
                    if comb_e > best_end_score:
                        best_end_score = comb_e
                    if comb_e >= 0.65 and tmpl_e >= 0.55:
                        last_end_sec = cur_sec

                idx_f += 1
        finally:
            try:
                proc.stdout.close()
            except Exception:
                pass
            proc.wait()

        if has_start:
            if first_start_sec is not None and last_end_sec is not None and last_end_sec > first_start_sec:
                cut_start = max(0.0, round(first_start_sec - 0.10, 2))
                cut_end = round(last_end_sec + 0.10, 2)
                sim_pct = max(0.0, min(100.0, ((best_start_score + best_end_score) / 2.0) * 100.0))
                return cut_start, cut_end, sim_pct
            sim_pct = max(0.0, min(100.0, min(best_start_score, best_end_score) * 100.0))
            return None, None, sim_pct
        else:
            sim_pct = max(0.0, min(100.0, best_end_score * 100.0))
            if last_end_sec is not None:
                return 0.0, round(last_end_sec + 0.10, 2), sim_pct
            return None, None, sim_pct
    def ask_user_intro_not_found(episode_name, episode_path):
        done_evt = threading.Event()
        result_holder = {"action": "skip", "data": None}

        def _show_dialog():
            if cancel_event.is_set():
                done_evt.set()
                return

            dlg = tk.Toplevel(root)
            dlg.title("Заставка не найдена")
            dlg.geometry("500x265")
            dlg.resizable(False, False)
            dlg.grab_set()
            dlg.attributes("-topmost", True)

            tk.Label(
                dlg,
                text=f"Начальная заставка в серии\n«{episode_name}»\nне найдена.",
                font=("Arial", 11, "bold"),
                fg="#D84315",
                justify="center",
                wraplength=460
            ).pack(pady=(16, 8), padx=15)

            tk.Label(
                dlg,
                text="Выберите дальнейшее действие (титры в конце серии будут обработаны как обычно):",
                font=("Arial", 9),
                fg="#444444",
                justify="center",
                wraplength=460
            ).pack(pady=(0, 12), padx=15)

            def on_skip():
                result_holder["action"] = "skip"
                dlg.destroy()
                done_evt.set()

            def on_pick(mode):
                dlg.grab_release()
                dlg.withdraw()
                picked = open_intro_picker(
                    episode_path,
                    init_state=None,
                    window_title=f"Заставка для: {episode_name}"
                )
                if picked is not None:
                    result_holder["action"] = mode
                    result_holder["data"] = picked
                    dlg.destroy()
                    done_evt.set()
                else:
                    dlg.deiconify()
                    dlg.grab_set()

            btn_box = tk.Frame(dlg)
            btn_box.pack(fill="x", padx=25, pady=4)

            tk.Button(
                btn_box, text="Пропустить (не вырезать заставку в этой серии)",
                font=("Arial", 9, "bold"), bg="#EEEEEE", command=on_skip, pady=6
            ).pack(fill="x", pady=3)

            tk.Button(
                btn_box, text="Задать заставку только для этой серии",
                font=("Arial", 9, "bold"), bg="#E3F2FD", fg="#0D47A1",
                command=lambda: on_pick("once"), pady=6
            ).pack(fill="x", pady=3)

            tk.Button(
                btn_box, text="Задать заставку для дальнейших серий (смена сезона)",
                font=("Arial", 9, "bold"), bg="#E8F5E9", fg="#1B5E20",
                command=lambda: on_pick("future"), pady=6
            ).pack(fill="x", pady=3)

            dlg.protocol("WM_DELETE_WINDOW", on_skip)

        root.after(0, _show_dialog)
        done_evt.wait()
        return result_holder["action"], result_holder["data"]
    def close_app():
        root.destroy()
        sys.exit(0)

    def open_output_folder():
        if do_concat and os.path.exists(final_output_path):
            subprocess.Popen(f'explorer /select,"{final_output_path}"', shell=True)
        elif not do_concat and os.path.exists(trimmed_parts_dir):
            subprocess.Popen(f'explorer "{trimmed_parts_dir}"', shell=True)
        elif os.path.exists(final_dir_path):
            subprocess.Popen(f'explorer "{final_dir_path}"', shell=True)
        close_app()


    def on_cancel_or_close():
        if is_finished["val"]:
            close_app()
            return
        if cancel_event.is_set():
            return

        confirm = messagebox.askyesno(
            "Подтверждение отмены",
            "Вы действительно хотите отменить обработку?\n\n"
            "Все уже обработанные серии и временные файлы будут безвозвратно удалены.",
            parent=root
        )
        if not confirm:
            return

        cancel_event.set()
        btn_action.config(state="disabled", text="Отмена и очистка...")
        log_msg("\n[ОТМЕНА] Прерывание процесса и удаление временных файлов...", "Отмена операции...")
        with process_lock:
            if active_process is not None:
                try:
                    active_process.kill()
                except Exception:
                    pass

    bottom_bar = tk.Frame(root)
    bottom_bar.pack(fill="x", padx=20, pady=(0, 12))

    btns_container = tk.Frame(bottom_bar)
    btns_container.pack()

    btn_open_folder = tk.Button(
        btns_container, text="Открыть папку с файлом", bg="#1976D2", fg="white",
        font=("Arial", 10, "bold"), command=open_output_folder, width=22, pady=5
    )

    btn_action = tk.Button(
        btns_container, text="Отменить", bg="#E53935", fg="white",
        font=("Arial", 11, "bold"), command=on_cancel_or_close, width=16, pady=5
    )
    btn_action.pack(side="left", padx=4)

    tk.Label(bottom_bar, text="by Noobiara", font=("Arial", 10, "italic"), fg="#888888").place(relx=1.0, rely=1.0, anchor="se")
    def on_force_exit():
        if is_finished["val"]:
            close_app()
            return
        with process_lock:
            if active_process is not None:
                try:
                    active_process.kill()
                except Exception:
                    pass
        os._exit(0)
    root.protocol("WM_DELETE_WINDOW", on_force_exit)

    def is_real_name_line(line_str):
        words = [w for w in line_str.split() if sum(c.isalpha() for c in w) >= 3]
        if len(words) < 2:
            return False
        vowels = set("аеёиоуыэюяaeiouy")
        valid_words = [w for w in words if any(c in vowels for c in w)]
        return len(valid_words) >= 2

    def find_credits_keyword(bgr_img, allow_list_fallback=True):
        h, w = bgr_img.shape[:2]
        cropped = bgr_img[int(h * 0.05):int(h * 0.95), int(w * 0.15):int(w * 0.85)]

        gray = cv2.cvtColor(cropped, cv2.COLOR_BGR2GRAY)
        b, g, r = cv2.split(cropped)

        blur_b = cv2.GaussianBlur(b, (0, 0), 2.0)
        sharp_b = cv2.addWeighted(b, 1.8, blur_b, -0.8, 0)
        _, blue_otsu = cv2.threshold(cv2.bitwise_not(sharp_b), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

        for img_variant in (gray, blue_otsu):
            raw_text = run_tesseract_ram(img_variant)
            for kw in CREDITS_KEYWORDS:
                if kw in raw_text:
                    return kw
            if allow_list_fallback and np.std(gray) < 42:
                name_lines = [ln.strip() for ln in raw_text.splitlines() if is_real_name_line(ln.strip())]
                if len(name_lines) >= 4:
                    return f"список имён ({len(name_lines)} строк)"
        return None
    
    def encode_segment(src_path, start_t, dur_t, out_path, apply_end_fade=False):
        tmp_out = out_path + ".tmp"
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except Exception:
                pass

        # Жестко фиксируем fps=25 (или 24/30) и формат пикселей, чтобы все куски
        base_vf = f"fps=25,scale=-2:'min({selected_height},ih)'"
        if apply_end_fade and dur_t > 2.0:
            fade_start = dur_t - 0.5
            vf_filter = f"{base_vf},fade=t=out:st={fade_start:.2f}:d=0.5"
            # aresample=async=1 выравнивает звук по таймкодам видео
            af_filter = f"aresample=async=1:first_pts=0,afade=t=out:st={fade_start:.2f}:d=0.5"
        else:
            vf_filter = base_vf
            af_filter = "aresample=async=1:first_pts=0"

        run_cmd([
            FFMPEG_BIN, "-y", "-v", "error",
            "-ss", f"{start_t:.2f}",
            "-i", src_path,
            "-t", f"{dur_t:.2f}",
            "-fflags", "+genpts",
            "-vf", vf_filter,
            "-af", af_filter,
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-crf", selected_quality, "-preset", selected_speed,
            "-video_track_timescale", "25000",  # Единый таймскейл для всех серий
            "-max_muxing_queue_size", "1024",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", selected_audio_bitrate,
            "-shortest",  # Обрезает лишние миллисекунды звука/видео на стыках
            "-f", "mp4", tmp_out
        ])
        os.replace(tmp_out, out_path)

    def worker():
        try:
            need_reencode = do_trim or cut_credits
            total_steps = len(files) + (1 if do_concat else 0)
            set_progress(0, total_steps)
            processed_files = []

            if need_reencode:
                log_msg(f"Параметры кодирования: {selected_height}p | CRF {selected_quality} | Звук {selected_audio_bitrate} | Скорость {selected_speed}")
                if do_trim:
                    if active_intro["start_set"]:
                        log_msg(
                            f"[ИНТРО] Эталон границ заставки ({active_intro['start_sec']:.1f} с — {active_intro['end_sec']:.1f} с) загружен в RAM...",
                            "Подготовка эталона заставки..."
                        )
                    else:
                        log_msg(
                            f"[ИНТРО] Эталон конца заставки ({active_intro['end_sec']:.1f} сек) загружен в RAM...",
                            "Подготовка эталона заставки..."
                        )
                    refresh_active_refs()
                    if active_intro["end_ref"] is None:
                        raise FileNotFoundError("Не удалось подготовить эталонный кадр заставки из выбранной серии!")

                log_msg(f"Найдено серий для обработки: {len(files)}")
                os.makedirs(trimmed_parts_dir, exist_ok=True)
                with open(state_file, "w", encoding="utf-8") as sf:
                    json.dump(current_signature, sf, ensure_ascii=False, indent=2)

                for idx, file in enumerate(files, 1):
                    out_piece_name = f"{idx}.mp4" if do_concat else f"{os.path.splitext(file)[0]}.mp4"
                    output_piece = os.path.join(trimmed_parts_dir, out_piece_name)

                    if resume_mode and os.path.exists(output_piece) and os.path.getsize(output_piece) > 1024:
                        log_msg(f"\n[{idx}/{len(files)}] Пропуск (уже готово): {file}")
                        processed_files.append(out_piece_name)
                        timer_state["skipped_count"] += 1
                        set_progress(idx)
                        continue



                    if cancel_event.is_set():
                        raise InterruptedError("Отменено пользователем")

                    cut_start = 0.0
                    cut_end = 0.0
                    full_file_path = os.path.join(chosen_dir_path, file)
                    log_msg(f"\nОбработка [{idx}/{len(files)}]: {file}", f"Обработка серии {idx} из {len(files)}: {file}")

                    if do_trim:
                        if keep_first_intro and idx == 1:
                            log_msg("Заставка первой серии оставлена без обрезки.")
                        else:
                            log_msg("Поиск границ заставки в RAM...")
                            found_s, found_e, sim_pct = find_intro_bounds_by_frames(full_file_path)
                            if found_e is not None:
                                cut_start = found_s
                                cut_end = found_e
                                if cut_start > 0.0:
                                    log_msg(f"Заставка найдена: с {cut_start:.2f} по {cut_end:.2f} сек. (схожесть: {sim_pct:.0f}%)")
                                else:
                                    log_msg(f"Конец заставки найден на {cut_end:.2f} сек. (схожесть: {sim_pct:.0f}%)")
                            else:
                                log_msg(f"[ВНИМАНИЕ] Заставка не найдена (макс. схожесть: {sim_pct:.0f}%). Ожидание выбора пользователя...", "Ожидание выбора действия...")
                                action, new_data = ask_user_intro_not_found(file, full_file_path)
                                if cancel_event.is_set():
                                    raise InterruptedError("Отменено пользователем")

                                if action == "skip":
                                    cut_start = 0.0
                                    cut_end = 0.0
                                    log_msg("Пользователь выбрал: пропустить вырезку заставки в этой серии.")
                                elif action == "once" and new_data is not None:
                                    cut_start = max(0.0, round(new_data["start_sec"] - 0.10, 2)) if new_data["start_set"] else 0.0
                                    cut_end = round(new_data["end_sec"] + 0.10, 2)
                                    log_msg(f"Заданы границы только для этой серии: {cut_start:.2f} с — {cut_end:.2f} с.")
                                elif action == "future" and new_data is not None:
                                    active_intro["start_set"] = new_data["start_set"]
                                    active_intro["start_sec"] = new_data["start_sec"]
                                    active_intro["start_frame"] = new_data["start_frame"]
                                    active_intro["end_set"] = new_data["end_set"]
                                    active_intro["end_sec"] = new_data["end_sec"]
                                    active_intro["end_frame"] = new_data["end_frame"]
                                    refresh_active_refs()
                                    cut_start = max(0.0, round(new_data["start_sec"] - 0.10, 2)) if new_data["start_set"] else 0.0
                                    cut_end = round(new_data["end_sec"] + 0.10, 2)
                                    log_msg(f"Новый эталон заставки задан для текущей и дальнейших серий: {cut_start:.2f} с — {cut_end:.2f} с.")
                    file_total_dur = get_video_duration(full_file_path)
                    detected_credits_time = file_total_dur

                    if cut_credits:
                        log_msg("Распознавание текста титров в конце серии (OCR в RAM)...")
                        dynamic_window = max(
                            CREDITS_SCAN_MIN_SEC,
                            min(CREDITS_SCAN_MAX_SEC, file_total_dur * CREDITS_SCAN_PERCENT)
                        )
                        scan_start_sec = max(cut_end + 5.0, file_total_dur - dynamic_window)
                        scan_dur = max(1.0, file_total_dur - scan_start_sec)

                        for f_idx, frame_img in iter_frames_ram(full_file_path, scan_start_sec, scan_dur, fps=4, width=1280, height=720):
                            cur_sec = scan_start_sec + (float(f_idx) / 4.0)
                            is_near_end = (file_total_dur - cur_sec) <= 28.0
                            matched_kw = find_credits_keyword(frame_img, allow_list_fallback=is_near_end)
                            if matched_kw:
                                detected_credits_time = max(cut_end + 5.0, cur_sec - credits_offset)
                                log_msg(f"Титры найдены на {detected_credits_time:.2f} сек. (признак: «{matched_kw}»)")
                                break
                    output_piece = os.path.join(trimmed_parts_dir, out_piece_name)
                    apply_fade = bool(do_concat)

                    if cut_start > 0.2 and cut_end > cut_start:
                        part_a = os.path.join(trimmed_parts_dir, f"{idx}_a.mp4")
                        part_b = os.path.join(trimmed_parts_dir, f"{idx}_b.mp4")
                        part_list = os.path.join(trimmed_parts_dir, f"{idx}_parts.txt")

                        dur_b = detected_credits_time - cut_end
                        if dur_b <= 0:
                            dur_b = file_total_dur - cut_end

                        log_msg(f"Кодирование серии с вырезкой середины: [0.00..{cut_start:.2f}] + [{cut_end:.2f}..{cut_end + dur_b:.2f}] сек...")
                        encode_segment(full_file_path, 0.0, cut_start, part_a, apply_end_fade=False)
                        encode_segment(full_file_path, cut_end, dur_b, part_b, apply_end_fade=apply_fade)

                        with open(part_list, "w", encoding="utf-8") as plf:
                            plf.write(f"file '{idx}_a.mp4'\n")
                            plf.write(f"file '{idx}_b.mp4'\n")

                        run_cmd([
                            FFMPEG_BIN, "-y", "-v", "error",
                            "-f", "concat", "-safe", "0",
                            "-i", part_list, "-c", "copy", output_piece
                        ])

                        for tmp_f in (part_a, part_b, part_list):
                            try:
                                os.remove(tmp_f)
                            except Exception:
                                pass
                    else:
                        pure_duration = detected_credits_time - cut_end
                        if pure_duration <= 0:
                            pure_duration = file_total_dur - cut_end

                        log_msg(f"Кодирование серии (с {cut_end:.2f} до {cut_end + pure_duration:.2f} сек)...")
                        encode_segment(full_file_path, cut_end, pure_duration, output_piece, apply_end_fade=apply_fade)

                    processed_files.append(out_piece_name)
                    set_progress(idx)
            else:
                log_msg(f"Режим склейки без обрезки. Найдено файлов: {len(files)}", "Подготовка к склейке...")
                processed_files = files
                set_progress(len(files))

            if processed_files and do_concat:
                if cancel_event.is_set():
                    raise InterruptedError("Отменено пользователем")
                log_msg("\nНачало склейки итогового фильма...", "Склейка серий в один файл...")
                list_txt_path = os.path.join(trimmed_parts_dir, "list.txt") if need_reencode else root_list_txt
                with open(list_txt_path, "w", encoding="utf-8") as f:
                    for pf in processed_files:
                        f.write(f"file '{pf}'\n")
                run_cmd([
                    FFMPEG_BIN, "-y", "-v", "error",
                    "-f", "concat", "-safe", "0",
                    "-i", list_txt_path,
                    "-c", "copy",
                    "-max_interleave_delta", "0",
                    "-movflags", "+faststart",
                    final_output_path
                ])
                set_progress(total_steps)

            log_msg("Очистка временных файлов...", "Очистка временных файлов...")
            cleanup_temp_files(remove_final=False)

            def finish_success():
                is_finished["val"] = True
                total_spent = format_duration(time.time() - timer_state["start_ts"])
                lbl_eta.config(text=f"Затрачено времени: {total_spent}  |  Осталось: 00:00", fg="#2E7D32")
                done_msg = "Готово! Все временные файлы удалены." if do_concat else "Готово! Серии сохранены в папку «Готовые видео файлы»."
                lbl_status.config(text=done_msg, fg="#2E7D32")
                txt_log.config(state="normal")
                txt_log.insert(tk.END, "\n[ГОТОВО] Обработка завершена, временные файлы очищены.\n")
                txt_log.see(tk.END)
                txt_log.config(state="disabled")
                btn_open_folder.pack(side="left", padx=4)
                btn_action.config(
                    text="Завершить", bg="#4CAF50", fg="white",
                    state="normal", command=close_app
                )

            root.after(0, finish_success)

        except InterruptedError:
            cleanup_temp_files(remove_final=True)
            def finish_cancel():
                messagebox.showinfo("Отменено", "Обработка прервана. Все временные файлы удалены.")
                root.destroy()
                sys.exit(0)
            root.after(0, finish_cancel)

        except Exception as e:
            err_str = str(e)
            def finish_error():
                messagebox.showerror(
                    "Ошибка",
                    f"Произошла ошибка:\n{err_str}\n\n"
                    "Уже обработанные серии сохранены во временной папке — вы сможете продолжить работу после исправления."
                )
                root.destroy()
                sys.exit(1)
            root.after(0, finish_error)


    threading.Thread(target=worker, daemon=True).start()

def trigger_start():
    global do_trim, keep_first_intro, cut_credits, credits_offset, do_concat
    global selected_height, selected_quality, selected_audio_bitrate, selected_speed, final_output_filename

    raw_name = entry_out_name.get().strip()
    for bad_ch in '\\/:*?"<>|':
        raw_name = raw_name.replace(bad_ch, "")
    raw_name = raw_name.strip().rstrip(".")
    if not raw_name:
        raw_name = "Финальный результат"
    if not raw_name.lower().endswith(".mp4"):
        raw_name += ".mp4"
    final_output_filename = raw_name

    if not var_do_trim.get() and not var_cut_credits.get() and not var_concat.get():
        messagebox.showwarning("Внимание", "Выберите хотя бы одно действие:\n«Вырезать заставку», «Вырезать титры» или «Объединить все серии»!")
        return

    if var_do_trim.get():
        if not chosen_file_path or not intro_state["end_set"] or intro_state["end_sec"] <= 0 or intro_state["end_frame"] is None:
            messagebox.showerror("Ошибка", "Выберите серию-эталон и зафиксируйте КОНЕЦ заставки!")
            return
        if intro_state["start_set"] and (intro_state["start_frame"] is None or intro_state["start_sec"] >= intro_state["end_sec"]):
            messagebox.showerror("Ошибка", "Некорректно задано начало заставки! Начало должно быть раньше конца.")
            return

    if var_do_trim.get() or var_cut_credits.get():
        if cv2 is None or np is None:
            messagebox.showerror("Ошибка", "Не установлена библиотека OpenCV (cv2) или numpy!")
            return

    if var_cut_credits.get():
        if not os.path.exists(TESSERACT_CMD):
            messagebox.showerror("Ошибка", f"Не найден Tesseract OCR!\nПроверьте наличие файла:\n{TESSERACT_CMD}")
            return
        try:
            val = entry_credits_offset.get().strip().replace(",", ".")
            credits_offset = float(val)
        except ValueError:
            messagebox.showerror("Ошибка", "Корректировка границ титров должна быть числом (например: 0.5)!")
            return

    res_label = combo_resolution.get()
    qual_label = combo_quality.get()
    speed_label = combo_speed.get()

    selected_height = RESOLUTION_OPTIONS.get(res_label, "720")
    selected_quality, selected_audio_bitrate = QUALITY_OPTIONS.get(qual_label, ("28", "96k"))
    selected_speed = SPEED_OPTIONS.get(speed_label, "veryfast")

    save_config({
        "custom_keywords": saved_cfg["custom_keywords"],
        "resolution": res_label,
        "quality": qual_label,
        "speed": speed_label,
        "credits_offset": entry_credits_offset.get().strip().replace(",", ".")
    })

    do_trim = var_do_trim.get()
    keep_first_intro = var_keep_first_intro.get()
    cut_credits = var_cut_credits.get()
    do_concat = var_concat.get()
    start_processing_ui()

btn_start = tk.Button(right_col, text="ЗАПУСТИТЬ ОБРАБОТКУ", bg="#4CAF50", fg="white", font=("Arial", 14, "bold"), command=trigger_start, pady=14)
btn_start.pack(fill="x", pady=(6, 6))

footer_right = tk.Frame(right_col)
footer_right.pack(fill="x", pady=(2, 0))

tk.Button(
    footer_right,
    text="Справка",
    font=("Arial", 9, "bold"),
    bg="#E3F2FD",
    fg="#0D47A1",
    padx=10,
    pady=2,
    command=open_help_window
).pack(side="left")

tk.Label(footer_right, text="by Noobiara", font=("Arial", 10, "italic"), fg="#888888").pack(side="right")


root.mainloop()
