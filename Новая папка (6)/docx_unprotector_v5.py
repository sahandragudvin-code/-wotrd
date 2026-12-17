# -*- coding: utf-8 -*-
"""
Снятие защиты Word (.docx) v5.2
Поддерживает:
  1) обычную защиту редактирования/форм/рекомендацию "только чтение" в DOCX (без пароля);
  2) зашифрованные паролем документы Office (только при известном пароле);
  3) снятие блокировки Windows (Mark of the Web / Zone.Identifier).
"""
import os
import re
import sys
import stat
import zipfile
import tempfile
import shutil
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

try:
    import msoffcrypto
except ImportError:
    msoffcrypto = None

PROTECTION_TAG_NAMES = (
    "documentProtection",
    "writeProtection",
    "formProt",
    "readOnlyRecommended",
)

OLE_SIGNATURE = bytes.fromhex("D0CF11E0A1B11AE1")


# ---------- Mark of the Web ----------

def is_blocked_by_windows(path):
    if not sys.platform.startswith("win"):
        return False
    try:
        with open(path + ":Zone.Identifier", "rb"):
            return True
    except OSError:
        return False


def clear_zone_identifier(path):
    if not sys.platform.startswith("win"):
        return
    try:
        subprocess.run(
            ["cmd", "/c", "del", "/f", "/q", path + ":Zone.Identifier"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def unblock_file(path):
    if not sys.platform.startswith("win"):
        return False
    if not is_blocked_by_windows(path):
        return False
    clear_zone_identifier(path)
    return not is_blocked_by_windows(path)


# ---------- XML ----------

def clean_xml_protection(xml_bytes):
    text = xml_bytes.decode("utf-8", errors="strict")
    removed = 0
    for tag in PROTECTION_TAG_NAMES:
        pattern_self = re.compile(
            r"<(?:\w+:)?" + re.escape(tag) + r"\b[^>]*/\s*>", flags=re.DOTALL
        )
        text, n = pattern_self.subn("", text)
        removed += n
        pattern_pair = re.compile(
            r"<(?:\w+:)?" + re.escape(tag) + r"\b[^>]*>.*?</(?:\w+:)?"
            + re.escape(tag) + r"\s*>", flags=re.DOTALL
        )
        text, n = pattern_pair.subn("", text)
        removed += n

    import xml.etree.ElementTree as ET
    ET.fromstring(text.encode("utf-8"))
    return text.encode("utf-8"), removed


# ---------- Проверка шифрования ----------

def is_office_encrypted(path):
    """True, если файл — зашифрованный OLE-контейнер Office (нужен пароль)."""
    if msoffcrypto is None:
        return False
    try:
        with open(path, "rb") as f:
            office = msoffcrypto.OfficeFile(f)
            return bool(office.is_encrypted())
    except Exception:
        return False


def decrypt_office_document(input_path, password, output_path):
    if msoffcrypto is None:
        raise RuntimeError(
            "Не установлен модуль msoffcrypto-tool. "
            "Пересоберите программу или установите: pip install msoffcrypto-tool"
        )
    with open(input_path, "rb") as src:
        office = msoffcrypto.OfficeFile(src)
        if not office.is_encrypted():
            raise RuntimeError("Документ не распознан как зашифрованный файл Office.")
        office.load_key(password=password)
        with open(output_path, "wb") as dst:
            office.decrypt(dst)


# ---------- Основная логика ----------

def unprotect_docx(input_path, output_path, password=None):
    work_input = input_path
    temp_decrypted = None
    removed_total = 0

    clear_zone_identifier(input_path)

    try:
        if not zipfile.is_zipfile(input_path):
            with open(input_path, "rb") as f:
                signature = f.read(8)

            if signature == OLE_SIGNATURE:
                # Это OLE-контейнер. Проверяем, реально ли он зашифрован Office.
                if not is_office_encrypted(input_path):
                    raise ValueError(
                        "Файл не является DOCX и не похож на зашифрованный документ Word.\n"
                        "Возможно, это старый формат .doc или повреждённый файл."
                    )
                if not password:
                    raise ValueError("ENCRYPTED")
                fd, temp_decrypted = tempfile.mkstemp(prefix="docx_decrypted_", suffix=".docx")
                os.close(fd)
                try:
                    decrypt_office_document(input_path, password, temp_decrypted)
                except Exception as exc:
                    raise ValueError(
                        "Не удалось расшифровать документ. Проверьте пароль.\n"
                        f"Подробности: {exc}"
                    ) from exc
                work_input = temp_decrypted
            else:
                raise ValueError(
                    "Файл не является стандартным DOCX или зашифрованным документом Word.\n"
                    "Возможно, это старый формат .doc или повреждённый файл."
                )

        if not zipfile.is_zipfile(work_input):
            raise ValueError("После расшифровки файл не стал корректным DOCX-архивом.")

        out_dir = os.path.dirname(os.path.abspath(output_path))
        os.makedirs(out_dir, exist_ok=True)
        fd, temp_output = tempfile.mkstemp(prefix="docx_unprot_", suffix=".docx", dir=out_dir)
        os.close(fd)

        try:
            with zipfile.ZipFile(work_input, "r") as zin, \
                 zipfile.ZipFile(temp_output, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                if "word/document.xml" not in zin.namelist():
                    raise ValueError("В документе отсутствует word/document.xml.")

                for info in zin.infolist():
                    if info.is_dir():
                        zout.writestr(info, b"")
                        continue
                    data = zin.read(info.filename)
                    normalized = info.filename.replace("\\", "/")
                    if normalized.startswith("word/") and normalized.endswith(".xml"):
                        try:
                            data, count = clean_xml_protection(data)
                            removed_total += count
                        except Exception as exc:
                            raise ValueError(
                                f"Не удалось безопасно обработать XML {info.filename}: {exc}"
                            ) from exc

                    new_info = zipfile.ZipInfo(info.filename, info.date_time)
                    new_info.compress_type = zipfile.ZIP_DEFLATED
                    new_info.external_attr = info.external_attr
                    new_info.comment = info.comment
                    zout.writestr(new_info, data)

            with zipfile.ZipFile(temp_output, "r") as check:
                bad = check.testzip()
                if bad:
                    raise RuntimeError(f"Проверка DOCX не пройдена: повреждён элемент {bad}.")
                if "word/document.xml" not in check.namelist():
                    raise RuntimeError("В итоговом DOCX отсутствует основной документ.")

            if os.path.exists(output_path):
                try:
                    os.chmod(output_path, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
            shutil.move(temp_output, output_path)
            try:
                os.chmod(output_path, stat.S_IREAD | stat.S_IWRITE)
            except OSError:
                pass

            clear_zone_identifier(output_path)
        except Exception:
            try:
                os.remove(temp_output)
            except OSError:
                pass
            raise

        return removed_total
    finally:
        if temp_decrypted and os.path.exists(temp_decrypted):
            try:
                os.remove(temp_decrypted)
            except OSError:
                pass


# ---------- GUI ----------

class UnprotectApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Снятие защиты Word (.docx) v5.2")
        self.geometry("780x570")
        self.minsize(640, 500)
        self.configure(bg="#14171c")
        self._setup_styles()
        self._build_ui()

    def _setup_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")

        style.configure(".", background="#14171c", foreground="#e6e9ef",
                        font=("Segoe UI", 10))
        style.configure("TFrame", background="#14171c")
        style.configure("TLabel", background="#14171c", foreground="#e6e9ef")
        style.configure("Muted.TLabel", foreground="#9aa3b2", font=("Segoe UI", 9))
        style.configure("Title.TLabel", font=("Segoe UI", 14, "bold"))

        style.configure("TButton", font=("Segoe UI", 9, "bold"), padding=(10, 6),
                        background="#2b313b", foreground="#ffffff")
        style.map("TButton", background=[("active", "#3a4351")])
        style.configure("Primary.TButton", background="#3b82f6", foreground="#ffffff")
        style.map("Primary.TButton", background=[("active", "#2563eb")])

        # Явные цвета поля ввода, чтобы текст не сливался
        style.configure(
            "TEntry",
            fieldbackground="#1f2530",
            foreground="#ffffff",
            insertcolor="#ffffff",
            bordercolor="#3a4351",
            lightcolor="#3a4351",
            darkcolor="#3a4351",
            padding=(6, 4),
        )
        style.map(
            "TEntry",
            fieldbackground=[("disabled", "#222831"), ("!disabled", "#1f2530")],
            foreground=[("disabled", "#7a8290"), ("!disabled", "#ffffff")],
            selectbackground=[("!disabled", "#3b82f6")],
            selectforeground=[("!disabled", "#ffffff")],
        )

        # Диалоги (simpledialog) тоже подкрутим
        self.option_add("*Entry.background", "#1f2530")
        self.option_add("*Entry.foreground", "#ffffff")
        self.option_add("*Entry.insertBackground", "#ffffff")
        self.option_add("*Entry.selectBackground", "#3b82f6")

    def _build_ui(self):
        ttk.Label(self, text="Снятие защиты с документов Word (.docx)",
                  style="Title.TLabel").pack(anchor="w", padx=18, pady=(16, 3))
        ttk.Label(
            self,
            text="Снимает защиту редактирования (без пароля), расшифровывает документы "
                 "по известному паролю и убирает блокировку Windows (Mark of the Web).",
            style="Muted.TLabel", wraplength=720
        ).pack(anchor="w", padx=18, pady=(0, 14))

        ttk.Label(self, text="Исходный файл (.docx):").pack(anchor="w", padx=18)
        row1 = ttk.Frame(self); row1.pack(fill="x", padx=18, pady=(5, 12))
        self.var_src = tk.StringVar()
        ttk.Entry(row1, textvariable=self.var_src).pack(side="left", fill="x", expand=True)
        ttk.Button(row1, text="Выбрать файл...", command=self._pick_src).pack(side="left", padx=(8, 0))

        ttk.Label(self, text="Куда сохранить результат (.docx):").pack(anchor="w", padx=18)
        row2 = ttk.Frame(self); row2.pack(fill="x", padx=18, pady=(5, 12))
        self.var_dst = tk.StringVar()
        ttk.Entry(row2, textvariable=self.var_dst).pack(side="left", fill="x", expand=True)
        ttk.Button(row2, text="Сохранить как...", command=self._pick_dst).pack(side="left", padx=(8, 0))

        buttons = ttk.Frame(self); buttons.pack(fill="x", padx=18, pady=(2, 14))
        ttk.Button(buttons, text="Снять защиту", style="Primary.TButton",
                   command=self._process).pack(side="left")
        ttk.Button(buttons, text="Разблокировать (Mark of the Web)",
                   command=self._unblock_only).pack(side="left", padx=8)
        ttk.Button(buttons, text="Открыть папку", command=self._open_out_folder).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Очистить лог", command=self._clear_log).pack(side="left")

        ttk.Label(self, text="Журнал:").pack(anchor="w", padx=18, pady=(0, 3))
        self.log_box = tk.Text(self, height=13, bg="#191d24", fg="#dce1ea",
                               insertbackground="#ffffff", relief="flat",
                               font=("Consolas", 9), padx=10, pady=8,
                               wrap="word")
        self.log_box.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        self._log("[INFO] Готово. Пароль спрашивается только для реально зашифрованных документов.")

    def _log(self, msg):
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")

    def _clear_log(self):
        self.log_box.delete("1.0", "end")

    def _pick_src(self):
        path = filedialog.askopenfilename(
            title="Выберите документ Word",
            filetypes=[("Word Documents", "*.docx"), ("Все файлы", "*.*")]
        )
        if path:
            self.var_src.set(path)
            root, _ = os.path.splitext(path)
            self.var_dst.set(root + "_unlocked.docx")
            if is_blocked_by_windows(path):
                self._log("[INFO] У исходника есть блокировка Windows (Mark of the Web) — снимется автоматически.")
            if not zipfile.is_zipfile(path):
                with open(path, "rb") as f:
                    sig = f.read(8)
                if sig == OLE_SIGNATURE:
                    if is_office_encrypted(path):
                        self._log("[INFO] Файл зашифрован паролем Office. Понадобится пароль.")
                    else:
                        self._log("[WARN] Файл не DOCX и не зашифрованный Office (возможно .doc или повреждён).")

    def _pick_dst(self):
        current = self.var_dst.get().strip()
        initialdir = os.path.dirname(current) if current else os.getcwd()
        initialfile = os.path.basename(current) if current else "document_unlocked.docx"
        path = filedialog.asksaveasfilename(
            title="Сохранить документ без защиты",
            initialdir=initialdir,
            initialfile=initialfile,
            defaultextension=".docx",
            filetypes=[("Word Documents", "*.docx")]
        )
        if path:
            self.var_dst.set(path)

    def _open_out_folder(self):
        path = self.var_dst.get().strip()
        folder = os.path.dirname(os.path.abspath(path)) if path else os.getcwd()
        try:
            if sys.platform.startswith("win"):
                os.startfile(folder)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder])
        except Exception as exc:
            messagebox.showerror("Ошибка", f"Не удалось открыть папку:\n{exc}")

    def _unblock_only(self):
        src = self.var_src.get().strip()
        if not src or not os.path.isfile(src):
            messagebox.showwarning("Проверьте файл", "Выберите существующий файл для разблокировки.")
            return
        try:
            if not sys.platform.startswith("win"):
                self._log("[INFO] Mark of the Web актуален только для Windows.")
                return
            if unblock_file(src):
                self._log(f"[OK] Блокировка снята: {src}")
                messagebox.showinfo("Готово", "Блокировка Windows (Mark of the Web) снята.")
            else:
                self._log(f"[INFO] Файл не был заблокирован: {src}")
                messagebox.showinfo("Готово", "Файл не был заблокирован Windows.")
        except Exception as exc:
            self._log(f"[ERR] {exc}")
            messagebox.showerror("Ошибка", str(exc))

    def _process(self):
        src = self.var_src.get().strip()
        dst = self.var_dst.get().strip()
        if not src or not os.path.isfile(src):
            messagebox.showwarning("Проверьте файл", "Выберите существующий исходный файл.")
            return
        if not dst:
            messagebox.showwarning("Проверьте путь", "Укажите путь сохранения итогового DOCX.")
            return
        if not dst.lower().endswith(".docx"):
            dst += ".docx"
            self.var_dst.set(dst)
        if os.path.abspath(src).lower() == os.path.abspath(dst).lower():
            messagebox.showwarning("Разные пути", "Выберите другое имя или папку для результата.")
            return

        password = None
        if not zipfile.is_zipfile(src):
            with open(src, "rb") as f:
                signature = f.read(8)
            if signature == OLE_SIGNATURE:
                if not is_office_encrypted(src):
                    msg = ("Файл не является DOCX и не является зашифрованным документом Word.\n"
                           "Скорее всего это старый .doc или повреждённый файл — пароль тут не поможет.")
                    self._log(f"[ERR] {msg}")
                    messagebox.showerror("Неподдерживаемый файл", msg)
                    return
                password = simpledialog.askstring(
                    "Пароль документа",
                    "Документ зашифрован паролем на открытие.\nВведите известный пароль Word:",
                    show="*", parent=self
                )
                if password is None:
                    self._log("[INFO] Операция отменена пользователем.")
                    return
                if password == "":
                    messagebox.showwarning("Пароль", "Пароль не может быть пустым.")
                    return

        try:
            self._log(f"[INFO] Обработка: {src}")
            count = unprotect_docx(src, dst, password)
            self._log(f"[OK] Готово: {dst}")
            self._log(f"     Удалено элементов защиты XML: {count}")
            self._log("     Блокировка Windows (Mark of the Web) снята с исходника и результата.")
            messagebox.showinfo("Готово", f"Файл успешно сохранён:\n{dst}")
        except ValueError as exc:
            if str(exc) == "ENCRYPTED":
                messagebox.showerror("Требуется пароль", "Для расшифровки зашифрованного документа нужен пароль.")
            else:
                self._log(f"[ERR] {exc}")
                messagebox.showerror("Ошибка обработки", str(exc))
        except PermissionError:
            msg = "Нет доступа к файлу. Закройте его в Word или выберите другую папку."
            self._log(f"[ERR] {msg}")
            messagebox.showerror("Ошибка доступа", msg)
        except Exception as exc:
            self._log(f"[ERR] {exc}")
            messagebox.showerror("Ошибка", str(exc))


if __name__ == "__main__":
    app = UnprotectApp()
    app.mainloop()