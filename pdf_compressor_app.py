"""
PDF Compressor - GUI Application
Compress PDF files to a target total size or fraction of original size.
Uses PyMuPDF (fitz) for rendering and JPEG recompression of scanned/image-based PDFs.

Version: 1.0
License: MIT
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import fitz  # PyMuPDF
import os
import sys
import json
import threading
import time
from pathlib import Path

# ─── Configuration ───────────────────────────────────────────────────────────

CONFIG_PATH = Path.home() / ".pdf_compressor_config.json"
DEFAULT_CONFIG = {
    "last_directory": "",
    "mode": "total",          # "total" or "fraction"
    "target_mb": "4.0",
    "fraction": "4",
    "output_mode": "subfolder",  # "subfolder" or "replace"
    "output_dirname": "compressed",
}

FRACTIONS = ["2", "3", "4", "5", "8", "10"]

# ─── Helpers ──────────────────────────────────────────────────────────────────

def load_config():
    try:
        if CONFIG_PATH.exists():
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            for k, v in DEFAULT_CONFIG.items():
                if k not in cfg:
                    cfg[k] = v
            return cfg
    except Exception:
        pass
    return dict(DEFAULT_CONFIG)

def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
    except Exception:
        pass

def format_size(size_bytes):
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    else:
        return f"{size_bytes / (1024 * 1024):.2f} MB"

def get_size_mb(path):
    return os.path.getsize(str(path)) / (1024 * 1024)

# ─── PDF Analysis ────────────────────────────────────────────────────────────

def analyze_pdf(filepath):
    """Analyze a PDF: pages, image count, type classification."""
    try:
        doc = fitz.open(str(filepath))
        pages = len(doc)
        total_images = 0
        for page_num in range(pages):
            images = doc[page_num].get_images(full=True)
            total_images += len(images)
        doc.close()
        file_size = get_size_mb(filepath)
        is_image_heavy = total_images >= max(pages * 0.5, 1) or (pages == 1 and file_size > 0.3)
        return {
            "pages": pages,
            "total_images": total_images,
            "file_size_mb": file_size,
            "is_image_heavy": is_image_heavy,
        }
    except Exception as e:
        return {
            "pages": 0,
            "total_images": 0,
            "file_size_mb": 0,
            "is_image_heavy": False,
            "error": str(e),
        }

# ─── Compression Engine ──────────────────────────────────────────────────────

def compress_single(input_path, output_path, target_size_mb, progress_callback=None):
    """
    Compress a single PDF to approximate target_size_mb.
    Uses lossless compression first, then falls back to image recompression
    with binary search on JPEG quality.
    Returns (final_size_mb, method_used).
    """
    doc = fitz.open(str(input_path))
    pages = len(doc)

    # Step 1: Try lossless compression
    temp_lossless = output_path.parent / f"_temp_ll_{input_path.stem}.pdf"
    try:
        doc.save(
            str(temp_lossless),
            garbage=4,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
        )
        ll_size = get_size_mb(temp_lossless)

        if ll_size <= target_size_mb:
            doc.close()
            if temp_lossless != output_path:
                if output_path.exists():
                    output_path.unlink()
                temp_lossless.rename(output_path)
            return ll_size, "lossless"
    except Exception:
        if temp_lossless.exists():
            temp_lossless.unlink()

    # Clean up lossless temp if we're going to image compression
    if temp_lossless.exists():
        temp_lossless.unlink()

    # Step 2: Image-based compression with binary search on JPEG quality
    best_path = None
    best_size = float('inf')
    best_quality = None

    # Try different quality levels with binary-search-like approach
    qualities_to_try = [70, 50, 30, 15, 85, 40, 25, 10]
    tried = set()

    for quality in qualities_to_try:
        if quality in tried:
            continue
        tried.add(quality)

        temp_path = output_path.parent / f"_temp_q{quality}_{input_path.stem}.pdf"
        try:
            new_doc = fitz.open()
            for page_num in range(pages):
                page = doc[page_num]
                pix = page.get_pixmap(alpha=False)
                img_bytes = pix.tobytes("jpg", quality)
                new_page = new_doc.new_page(
                    width=page.rect.width, height=page.rect.height
                )
                new_page.insert_image(new_page.rect, stream=img_bytes)

            new_doc.save(str(temp_path), garbage=4, deflate=True, deflate_images=True)
            new_doc.close()

            size_mb = get_size_mb(temp_path)

            # Keep the best result (closest to target without going under too much, or smallest if all are over)
            if abs(size_mb - target_size_mb) < abs(best_size - target_size_mb):
                if best_path and best_path.exists():
                    best_path.unlink()
                best_path = temp_path
                best_size = size_mb
                best_quality = quality
            else:
                temp_path.unlink()

            # Good enough
            if abs(size_mb - target_size_mb) <= max(target_size_mb * 0.1, 0.05):
                break

        except Exception:
            if temp_path.exists():
                temp_path.unlink()

    doc.close()

    # If still too large, try reducing resolution
    if best_size > target_size_mb * 1.2:
        for scale in [0.85, 0.7]:
            for quality in [40, 25]:
                temp_path = output_path.parent / f"_temp_s{scale}_q{quality}_{input_path.stem}.pdf"
                try:
                    doc2 = fitz.open(str(input_path))
                    new_doc = fitz.open()
                    mat = fitz.Matrix(scale, scale)
                    for page_num in range(pages):
                        page = doc2[page_num]
                        pix = page.get_pixmap(matrix=mat, alpha=False)
                        img_bytes = pix.tobytes("jpg", quality)
                        new_page = new_doc.new_page(
                            width=page.rect.width, height=page.rect.height
                        )
                        new_page.insert_image(new_page.rect, stream=img_bytes)
                    new_doc.save(str(temp_path), garbage=4, deflate=True)
                    new_doc.close()
                    doc2.close()

                    size_mb = get_size_mb(temp_path)
                    if size_mb < best_size or (
                        abs(size_mb - target_size_mb) < abs(best_size - target_size_mb)
                        and size_mb <= target_size_mb
                    ):
                        if best_path and best_path.exists():
                            best_path.unlink()
                        best_path = temp_path
                        best_size = size_mb
                    else:
                        temp_path.unlink()

                    if size_mb <= target_size_mb * 1.1:
                        break
                except Exception:
                    if temp_path.exists():
                        temp_path.unlink()
            if best_size <= target_size_mb * 1.1:
                break

    # Move best result to output
    if best_path:
        if best_path != output_path:
            if output_path.exists():
                output_path.unlink()
            best_path.rename(output_path)
    else:
        # Fallback: just copy with lossless
        doc_fb = fitz.open(str(input_path))
        doc_fb.save(str(output_path), garbage=4, deflate=True, deflate_images=True)
        doc_fb.close()
        best_size = get_size_mb(output_path)

    # Clean up any remaining temp files
    for f in output_path.parent.glob(f"_temp_*{input_path.stem}*"):
        try:
            f.unlink()
        except Exception:
            pass

    return best_size, f"image (Q={best_quality})" if best_quality else "image"

# ─── Main Application ────────────────────────────────────────────────────────

class PDFCompressorApp:
    def __init__(self, root):
        self.root = root
        self.root.title("PDF Compressor v1.0")
        self.root.geometry("900x680")
        self.root.minsize(750, 500)

        # Load config
        self.config = load_config()

        # State
        self.pdf_files = []          # list of {path, info}
        self.compressing = False
        self.cancel_flag = threading.Event()
        self.results = []            # compression results

        # Build UI
        self.build_ui()
        self.apply_config_to_ui()

        # Set close handler
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ── UI Construction ──────────────────────────────────────────────────

    def build_ui(self):
        # Style
        style = ttk.Style()
        style.theme_use("clam")

        main_pad = {"padx": 10, "pady": 5}

        # ── Row 0: Directory Selection ──
        dir_frame = ttk.LabelFrame(self.root, text="Directory", padding=10)
        dir_frame.pack(fill="x", **main_pad)

        ttk.Label(dir_frame, text="Root:").pack(side="left")

        self.dir_var = tk.StringVar()
        self.dir_entry = ttk.Entry(dir_frame, textvariable=self.dir_var, width=60)
        self.dir_entry.pack(side="left", fill="x", expand=True, padx=(5, 5))

        ttk.Button(dir_frame, text="Browse...", command=self.browse_directory).pack(side="left", padx=2)
        ttk.Button(dir_frame, text="Scan", command=self.scan_directory).pack(side="left", padx=2)

        # ── Row 1: File List ──
        list_frame = ttk.LabelFrame(self.root, text="PDF Files", padding=10)
        list_frame.pack(fill="both", expand=True, **main_pad)

        # Treeview with checkboxes via tags
        columns = ("checked", "name", "size", "pages", "type")
        self.tree = ttk.Treeview(list_frame, columns=columns, show="headings",
                                  selectmode="extended", height=10)

        self.tree.heading("checked", text="")
        self.tree.heading("name", text="File Name")
        self.tree.heading("size", text="Size")
        self.tree.heading("pages", text="Pages")
        self.tree.heading("type", text="Type")

        self.tree.column("checked", width=30, anchor="center", stretch=False)
        self.tree.column("name", width=350)
        self.tree.column("size", width=100, anchor="e")
        self.tree.column("pages", width=60, anchor="center")
        self.tree.column("type", width=80, anchor="center")

        # Scrollbar
        tree_scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)

        self.tree.pack(side="left", fill="both", expand=True)
        tree_scroll.pack(side="right", fill="y")

        # Click to toggle checkbox
        self.tree.bind("<ButtonRelease-1>", self.on_tree_click)

        # Statistics label
        self.stats_var = tk.StringVar(value="Ready. Click [Scan] to find PDF files.")
        ttk.Label(list_frame, textvariable=self.stats_var).pack(anchor="w", pady=(5, 0))

        # ── Row 2: Compression Settings ──
        settings_frame = ttk.Frame(self.root)
        settings_frame.pack(fill="x", **main_pad)

        # Mode selection (left)
        mode_frame = ttk.LabelFrame(settings_frame, text="Compression Mode", padding=10)
        mode_frame.pack(side="left", fill="both", expand=True, padx=(0, 5))

        self.mode_var = tk.StringVar(value=self.config["mode"])

        total_frame = ttk.Frame(mode_frame)
        total_frame.pack(fill="x", pady=2)
        self.total_rb = ttk.Radiobutton(total_frame, text="Target total size:", variable=self.mode_var,
                                         value="total", command=self.on_mode_change)
        self.total_rb.pack(side="left")
        self.target_mb_var = tk.StringVar(value=self.config["target_mb"])
        self.target_mb_entry = ttk.Entry(total_frame, textvariable=self.target_mb_var, width=6)
        self.target_mb_entry.pack(side="left", padx=3)
        ttk.Label(total_frame, text="MB").pack(side="left")

        fraction_frame = ttk.Frame(mode_frame)
        fraction_frame.pack(fill="x", pady=2)
        self.frac_rb = ttk.Radiobutton(fraction_frame, text="Reduce to 1 /", variable=self.mode_var,
                                        value="fraction", command=self.on_mode_change)
        self.frac_rb.pack(side="left")
        self.fraction_var = tk.StringVar(value=self.config["fraction"])
        self.fraction_cb = ttk.Combobox(fraction_frame, textvariable=self.fraction_var,
                                         values=FRACTIONS, width=3, state="readonly")
        self.fraction_cb.pack(side="left", padx=3)
        ttk.Label(fraction_frame, text="of original").pack(side="left")

        # Output settings (right)
        out_frame = ttk.LabelFrame(settings_frame, text="Output", padding=10)
        out_frame.pack(side="right", fill="both", expand=True, padx=(5, 0))

        self.out_mode_var = tk.StringVar(value=self.config["output_mode"])

        subfolder_frame = ttk.Frame(out_frame)
        subfolder_frame.pack(fill="x", pady=2)
        self.subfolder_rb = ttk.Radiobutton(subfolder_frame, text="Save to subfolder:",
                                              variable=self.out_mode_var, value="subfolder")
        self.subfolder_rb.pack(side="left")
        self.out_dir_var = tk.StringVar(value=self.config["output_dirname"])
        self.out_dir_entry = ttk.Entry(subfolder_frame, textvariable=self.out_dir_var, width=15)
        self.out_dir_entry.pack(side="left", padx=3)

        replace_frame = ttk.Frame(out_frame)
        replace_frame.pack(fill="x", pady=2)
        self.replace_rb = ttk.Radiobutton(replace_frame, text="Replace originals (backup recommended)",
                                            variable=self.out_mode_var, value="replace")
        self.replace_rb.pack(side="left")

        # ── Row 3: Progress ──
        progress_frame = ttk.LabelFrame(self.root, text="Progress", padding=10)
        progress_frame.pack(fill="x", **main_pad)

        self.progress = ttk.Progressbar(progress_frame, mode="determinate", length=400)
        self.progress.pack(fill="x", pady=(0, 5))

        self.status_var = tk.StringVar(value="Ready")
        status_label = ttk.Label(progress_frame, textvariable=self.status_var)
        status_label.pack(anchor="w")

        # ── Row 4: Action Buttons ──
        btn_frame = ttk.Frame(self.root)
        btn_frame.pack(fill="x", **main_pad)

        self.compress_btn = ttk.Button(btn_frame, text="Start Compression",
                                        command=self.start_compression)
        self.compress_btn.pack(side="left", padx=(0, 5))

        self.cancel_btn = ttk.Button(btn_frame, text="Stop", command=self.cancel_compression,
                                      state="disabled")
        self.cancel_btn.pack(side="left")

        # Result summary label
        self.result_var = tk.StringVar(value="")
        ttk.Label(btn_frame, textvariable=self.result_var, foreground="green").pack(
            side="right", padx=10)

    # ── Config ────────────────────────────────────────────────────────────

    def apply_config_to_ui(self):
        cfg = self.config
        if cfg["last_directory"] and os.path.isdir(cfg["last_directory"]):
            self.dir_var.set(cfg["last_directory"])
        self.target_mb_var.set(cfg["target_mb"])
        self.fraction_var.set(cfg["fraction"])
        self.mode_var.set(cfg["mode"])
        self.out_mode_var.set(cfg["output_mode"])
        self.out_dir_var.set(cfg["output_dirname"])
        self.on_mode_change()

    def save_current_config(self):
        self.config["last_directory"] = self.dir_var.get()
        self.config["mode"] = self.mode_var.get()
        self.config["target_mb"] = self.target_mb_var.get()
        self.config["fraction"] = self.fraction_var.get()
        self.config["output_mode"] = self.out_mode_var.get()
        self.config["output_dirname"] = self.out_dir_var.get()
        save_config(self.config)

    def on_mode_change(self):
        mode = self.mode_var.get()
        if mode == "total":
            self.target_mb_entry.configure(state="normal")
            self.fraction_cb.configure(state="disabled")
        else:
            self.target_mb_entry.configure(state="disabled")
            self.fraction_cb.configure(state="readonly")

    # ── Actions ───────────────────────────────────────────────────────────

    def browse_directory(self):
        directory = filedialog.askdirectory(title="Select Root Directory")
        if directory:
            self.dir_var.set(directory)
            self.scan_directory()

    def scan_directory(self):
        directory = self.dir_var.get().strip()
        if not directory:
            messagebox.showwarning("No Directory", "Please select a root directory first.")
            return
        if not os.path.isdir(directory):
            messagebox.showerror("Invalid Directory", f"Directory not found:\n{directory}")
            return

        base = Path(directory)
        pdf_paths = sorted(base.rglob("*.pdf"))

        if not pdf_paths:
            messagebox.showinfo("No PDFs", f"No PDF files found in:\n{directory}")
            return

        # Clear current list
        for item in self.tree.get_children():
            self.tree.delete(item)

        self.pdf_files = []

        # Analyze and populate
        self.status_var.set(f"Scanning {len(pdf_paths)} PDF files...")
        self.root.update_idletasks()

        total_size = 0
        image_count = 0
        text_count = 0
        error_count = 0

        for i, pdf_path in enumerate(pdf_paths):
            info = analyze_pdf(pdf_path)
            rel_name = str(pdf_path.relative_to(base))

            if "error" in info:
                error_count += 1
                continue

            total_size += info["file_size_mb"]
            if info["is_image_heavy"]:
                image_count += 1
            else:
                text_count += 1

            self.pdf_files.append({
                "path": pdf_path,
                "rel_name": rel_name,
                "info": info,
            })

            # Insert into tree
            type_str = "[IMG]" if info["is_image_heavy"] else "[TXT]"
            tag = "checked"
            self.tree.insert("", "end", iid=str(i),
                             values=("[v]", rel_name, format_size(info["file_size_mb"] * 1024 * 1024),
                                     info["pages"], type_str),
                             tags=(tag,))

            # Update progress periodically
            if i % 5 == 0:
                self.root.update_idletasks()

        count = len(self.pdf_files)
        self.stats_var.set(
            f"Found {count} PDF files | Total: {format_size(total_size * 1024 * 1024)} | "
            f"[IMG]: {image_count}, [TXT]: {text_count}"
            + (f" | Errors: {error_count}" if error_count else "")
        )
        self.status_var.set(f"Scanned {count} files. Ready to compress.")
        self.save_current_config()

    def on_tree_click(self, event):
        """Toggle checkmark on click in the first column."""
        region = self.tree.identify_region(event.x, event.y)
        if region == "cell":
            column = self.tree.identify_column(event.x)
            if column == "#1":  # Checkbox column
                item = self.tree.identify_row(event.y)
                if item:
                    tags = self.tree.item(item, "tags")
                    if "checked" in tags:
                        self.tree.item(item, tags=("unchecked",))
                        self.tree.set(item, "checked", "[ ]")
                    else:
                        self.tree.item(item, tags=("checked",))
                        self.tree.set(item, "checked", "[v]")
                    self.update_stats_label()

    def update_stats_label(self):
        """Update stats label based on checked items."""
        checked = 0
        total_sz = 0
        for item in self.tree.get_children():
            tags = self.tree.item(item, "tags")
            if "checked" in tags:
                checked += 1
                idx = int(item)
                if idx < len(self.pdf_files):
                    total_sz += self.pdf_files[idx]["info"]["file_size_mb"]

        count = len(self.tree.get_children())
        self.stats_var.set(
            f"Selected {checked}/{count} files | "
            f"Total selected: {format_size(total_sz * 1024 * 1024)}"
        )

    # ── Compression ───────────────────────────────────────────────────────

    def get_selected_files(self):
        """Return list of indices for checked files."""
        selected = []
        for item in self.tree.get_children():
            tags = self.tree.item(item, "tags")
            if "checked" in tags:
                selected.append(int(item))
        return selected

    def validate_settings(self):
        """Validate compression settings. Returns (ok, error_message)."""
        mode = self.mode_var.get()
        if mode == "total":
            try:
                target = float(self.target_mb_var.get())
                if target <= 0:
                    return False, "Target size must be greater than 0 MB."
                if target > 1000:
                    return False, "Target size too large (max 1000 MB)."
            except ValueError:
                return False, "Please enter a valid number for target size."
        else:
            try:
                frac = int(self.fraction_var.get())
                if frac < 2 or frac > 100:
                    return False, "Fraction must be between 2 and 100."
            except ValueError:
                return False, "Please select a valid fraction."
        return True, ""

    def start_compression(self):
        """Start the compression thread."""
        if self.compressing:
            return

        selected = self.get_selected_files()
        if not selected:
            messagebox.showwarning("No Selection", "Please select at least one PDF file.")
            return

        ok, err = self.validate_settings()
        if not ok:
            messagebox.showerror("Invalid Settings", err)
            return

        # Confirm replace mode
        if self.out_mode_var.get() == "replace":
            ans = messagebox.askyesno(
                "Confirm Replace",
                "This will replace the original PDF files with compressed versions.\n\n"
                "Make sure you have backups!\n\n"
                "Continue?",
                icon="warning"
            )
            if not ans:
                return

        # Setup
        self.compressing = True
        self.cancel_flag.clear()
        self.results = []
        self.compress_btn.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.result_var.set("")
        self.progress["value"] = 0
        self.progress["maximum"] = len(selected)

        # Save config
        self.save_current_config()

        # Start worker thread
        thread = threading.Thread(target=self._compress_worker, args=(selected,), daemon=True)
        thread.start()

        # Start progress polling
        self._poll_progress()

    def cancel_compression(self):
        """Cancel the running compression."""
        if self.compressing:
            self.cancel_flag.set()
            self.status_var.set("Cancelling... (finishing current file)")
            self.cancel_btn.configure(state="disabled")

    def _compress_worker(self, selected_indices):
        """Worker thread: compress all selected PDFs."""
        mode = self.mode_var.get()
        out_mode = self.out_mode_var.get()
        out_dirname = self.out_dir_var.get().strip() or "compressed"
        base_dir = Path(self.dir_var.get())

        # Calculate target sizes
        if mode == "total":
            target_total = float(self.target_mb_var.get())
            # Get total original size of selected files
            total_orig = sum(
                self.pdf_files[i]["info"]["file_size_mb"] for i in selected_indices
            )
            # Distribute proportionally
            targets = {}
            for i in selected_indices:
                orig = self.pdf_files[i]["info"]["file_size_mb"]
                proportion = orig / total_orig if total_orig > 0 else 1.0 / len(selected_indices)
                targets[i] = max(target_total * proportion, 0.03)
        else:
            fraction = int(self.fraction_var.get())
            targets = {
                i: max(self.pdf_files[i]["info"]["file_size_mb"] / fraction, 0.03)
                for i in selected_indices
            }

        completed = 0
        errors = []

        for idx in selected_indices:
            if self.cancel_flag.is_set():
                break

            pf = self.pdf_files[idx]
            input_path = pf["path"]
            target_mb = targets[idx]
            rel_name = pf["rel_name"]

            self._ui_status(f"Compressing: {rel_name} (target: {target_mb:.2f} MB)")

            # Determine output path
            if out_mode == "subfolder":
                output_dir = base_dir / out_dirname
                rel_parent = Path(rel_name).parent
                output_path = output_dir / rel_parent / Path(rel_name).name
            else:
                # Replace mode: compress to temp, then replace
                output_dir = base_dir / f"_pdf_compress_temp"
                rel_parent = Path(rel_name).parent
                output_path = output_dir / rel_parent / Path(rel_name).name

            output_path.parent.mkdir(parents=True, exist_ok=True)

            try:
                final_size, method = compress_single(input_path, output_path, target_mb)
                orig_size = pf["info"]["file_size_mb"]
                reduction = (1 - final_size / orig_size) * 100 if orig_size > 0 else 0

                self.results.append({
                    "name": rel_name,
                    "original": orig_size,
                    "compressed": final_size,
                    "reduction": reduction,
                    "method": method,
                    "success": True,
                })

            except Exception as e:
                errors.append(f"{rel_name}: {str(e)}")
                self.results.append({
                    "name": rel_name,
                    "original": pf["info"]["file_size_mb"],
                    "compressed": 0,
                    "reduction": 0,
                    "method": "error",
                    "success": False,
                    "error": str(e),
                })

            completed += 1
            self._ui_progress(completed)

        # After compression: handle replace mode
        if out_mode == "replace" and not self.cancel_flag.is_set():
            temp_dir = base_dir / f"_pdf_compress_temp"
            if temp_dir.exists():
                for r in self.results:
                    if r["success"]:
                        orig_path = base_dir / r["name"]
                        compressed_path = temp_dir / r["name"]
                        if compressed_path.exists():
                            try:
                                # Backup original
                                backup_path = orig_path.with_suffix(orig_path.suffix + ".bak")
                                if orig_path.exists():
                                    orig_path.rename(backup_path)
                                compressed_path.rename(orig_path)
                                # Remove backup if everything ok
                                if backup_path.exists():
                                    backup_path.unlink()
                            except Exception as e:
                                errors.append(f"Replace {r['name']}: {str(e)}")
                # Clean up temp dir
                try:
                    import shutil
                    shutil.rmtree(str(temp_dir), ignore_errors=True)
                except Exception:
                    pass

        # Done
        self.compressing = False

        # Final status
        total_orig = sum(r["original"] for r in self.results)
        total_comp = sum(r["compressed"] for r in self.results if r["success"])
        cancelled = self.cancel_flag.is_set()

        if cancelled:
            self._ui_status(f"Cancelled. Compressed {completed}/{len(selected_indices)} files.")
        elif errors:
            self._ui_status(f"Done with {len(errors)} error(s). "
                           f"Total: {format_size(total_orig * 1024 * 1024)} -> "
                           f"{format_size(total_comp * 1024 * 1024)}")
        else:
            self._ui_status(f"Done! "
                           f"{format_size(total_orig * 1024 * 1024)} -> "
                           f"{format_size(total_comp * 1024 * 1024)} "
                           f"({(1-total_comp/total_orig)*100:.0f}% reduction)" if total_orig > 0 else "Done!")

        # Show result in UI
        summary = f"Total: {format_size(total_comp * 1024 * 1024)}" if total_comp > 0 else ""
        self._ui_result(summary)
        self._ui_buttons_done()

        # Show errors if any
        if errors:
            self._ui_show_errors(errors)

        # Clean up temp files from subfolder mode too
        for d in [base_dir / out_dirname, base_dir]:
            for f in d.rglob("_temp_*.pdf"):
                try:
                    f.unlink()
                except Exception:
                    pass

    # ── Thread-safe UI updates ───────────────────────────────────────────

    def _ui_status(self, msg):
        self.root.after(0, lambda: self.status_var.set(msg))

    def _ui_progress(self, value):
        self.root.after(0, lambda: [
            self.progress.configure(value=value),
            self.root.update_idletasks(),
        ])

    def _ui_result(self, msg):
        self.root.after(0, lambda: self.result_var.set(msg))

    def _ui_buttons_done(self):
        def _done():
            self.compress_btn.configure(state="normal")
            self.cancel_btn.configure(state="disabled")
        self.root.after(0, _done)

    def _ui_show_errors(self, errors):
        def _show():
            messagebox.showwarning(
                "Compression Errors",
                "Some files had errors:\n\n" + "\n".join(errors[:10])
            )
        self.root.after(100, _show)

    def _poll_progress(self):
        """Periodically check if compression is done (for thread-safe UI updates)."""
        if self.compressing:
            self.root.after(200, self._poll_progress)
        else:
            # Ensure progress shows complete
            self.root.update_idletasks()

    # ── Close ─────────────────────────────────────────────────────────────

    def on_close(self):
        if self.compressing:
            if messagebox.askyesno("Exit?", "Compression is running. Cancel and exit?"):
                self.cancel_flag.set()
                self.root.destroy()
        else:
            self.save_current_config()
            self.root.destroy()

# ─── Entry Point ─────────────────────────────────────────────────────────────

def main():
    root = tk.Tk()

    # Set icon if available
    try:
        if getattr(sys, 'frozen', False):
            app_dir = Path(sys._MEIPASS)
        else:
            app_dir = Path(__file__).parent
        icon_path = app_dir / "icon.ico"
        if icon_path.exists():
            root.iconbitmap(str(icon_path))
    except Exception:
        pass

    app = PDFCompressorApp(root)
    root.mainloop()

if __name__ == "__main__":
    main()
