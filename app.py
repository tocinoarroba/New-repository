#!/usr/bin/env python3
"""Local PDF size optimizer. Uses Ghostscript when available."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
import json
import re
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parent
HOST, PORT = "127.0.0.1", 8765
MAX_UPLOAD = 250 * 1024 * 1024


def compress_pdf(source: Path, mode: str = "standard") -> tuple[Path, int]:
    gs = shutil.which("gs") or shutil.which("gswin64c") or shutil.which("gswin32c")
    if not gs:
        raise RuntimeError("Ghostscript n’est pas installé. Installez-le avec : brew install ghostscript")

    original_size = source.stat().st_size
    plans = [(200, 88, "DCTEncode"), (180, 86, "DCTEncode"), (160, 84, "DCTEncode"),
             (140, 82, "DCTEncode"), (120, 78, "DCTEncode"), (110, 75, "DCTEncode"),
             (100, 72, "DCTEncode"), (300, 92, "FlateEncode")]
    aggressive_plans = plans + [(90, 68, "DCTEncode"), (80, 62, "DCTEncode"), (72, 56, "DCTEncode")]
    best_path, best_size = None, original_size
    work = Path(tempfile.mkdtemp(prefix="pdf-sizer-"))
    try:
        # Standard mode keeps text/vector content. Aggressive mode also tries a page raster
        # fallback, which trades selectable text and some fine detail for a smaller file.
        selected_plans = aggressive_plans if mode == "aggressive" else plans
        for index, (dpi, quality, image_filter) in enumerate(selected_plans):
            output = work / f"candidate-{index}.pdf"
            command = [
                gs, "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite",
                "-dCompatibilityLevel=1.4", "-dDetectDuplicateImages=true",
                "-dCompressFonts=true", "-dSubsetFonts=true", "-dEmbedAllFonts=true",
                "-dColorImageDownsampleType=/Bicubic", "-dGrayImageDownsampleType=/Bicubic",
                f"-dColorImageResolution={dpi}", f"-dGrayImageResolution={dpi}",
                f"-dMonoImageResolution={max(150, dpi)}", "-dDownsampleColorImages=true",
                "-dDownsampleGrayImages=true", "-dDownsampleMonoImages=true",
                "-dAutoFilterColorImages=false", "-dAutoFilterGrayImages=false",
                f"-dColorImageFilter=/{image_filter}", f"-dGrayImageFilter=/{image_filter}",
                f"-dJPEGQ={quality}", f"-sOutputFile={output}", str(source),
            ]
            result = subprocess.run(command, capture_output=True, text=True, timeout=180)
            if result.returncode != 0 or not output.exists() or output.stat().st_size == 0:
                continue
            size = output.stat().st_size
            if size < best_size:
                best_path, best_size = output, size
        if mode == "aggressive":
            for dpi, quality in [(144, 78), (120, 70), (96, 62)]:
                try:
                    raster_pdf = rasterize_pdf(source, work, dpi, quality)
                except (RuntimeError, subprocess.TimeoutExpired):
                    continue
                size = raster_pdf.stat().st_size
                if size < best_size:
                    best_path, best_size = raster_pdf, size
        if best_path is None:
            raise RuntimeError("Aucune compression n’a produit un PDF valide plus léger que l’original. Aucun fichier n’a été téléchargé.")
        selected = source.parent / "compressed.pdf"
        shutil.copyfile(best_path, selected)
        return selected, best_size
    finally:
        shutil.rmtree(work, ignore_errors=True)


def jpeg_dimensions_and_colors(data: bytes):
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        while i < len(data) and data[i] == 0xFF:
            i += 1
        if i >= len(data):
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if i + 1 >= len(data):
            break
        segment_length = int.from_bytes(data[i:i + 2], "big")
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height = int.from_bytes(data[i + 3:i + 5], "big")
            width = int.from_bytes(data[i + 5:i + 7], "big")
            components = data[i + 7]
            colorspace = {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}.get(components)
            if width and height and colorspace:
                return width, height, colorspace
        if segment_length < 2:
            break
        i += segment_length
    raise RuntimeError("Ghostscript a produit une image JPEG illisible.")


def make_image_pdf(jpeg_paths, dpi: int, output: Path):
    if not jpeg_paths:
        raise RuntimeError("Aucune page n’a pu être convertie en image.")
    objects = [b""] * (2 + 3 * len(jpeg_paths))
    page_ids = [5 + 3 * index for index in range(len(jpeg_paths))]
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(jpeg_paths)} >>".encode("ascii")

    for index, image_path in enumerate(jpeg_paths):
        image_data = image_path.read_bytes()
        width, height, colorspace = jpeg_dimensions_and_colors(image_data)
        image_id, content_id, page_id = 3 + 3 * index, 4 + 3 * index, 5 + 3 * index
        objects[image_id - 1] = (
            f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} "
            f"/ColorSpace {colorspace} /BitsPerComponent 8 /Filter /DCTDecode "
            f"/Length {len(image_data)} >>\nstream\n".encode("ascii")
            + image_data + b"\nendstream"
        )
        page_width = width * 72 / dpi
        page_height = height * 72 / dpi
        content = f"q\n{page_width:.3f} 0 0 {page_height:.3f} 0 0 cm\n/Im0 Do\nQ\n".encode("ascii")
        objects[content_id - 1] = (
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii")
            + content + b"endstream"
        )
        objects[page_id - 1] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_width:.3f} {page_height:.3f}] "
            f"/Resources << /XObject << /Im0 {image_id} 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")

    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for object_id, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{object_id} 0 obj\n".encode("ascii"))
        pdf.extend(body)
        pdf.extend(b"\nendobj\n")
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    output.write_bytes(pdf)
    return output


def rasterize_pdf(source: Path, work: Path, dpi: int, quality: int) -> Path:
    gs = shutil.which("gs") or shutil.which("gswin64c") or shutil.which("gswin32c")
    pages_dir = work / f"raster-{dpi}"
    pages_dir.mkdir()
    pattern = pages_dir / "page-%04d.jpg"
    result = subprocess.run([
        gs, "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=jpeg",
        f"-r{dpi}", f"-dJPEGQ={quality}", "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4",
        f"-sOutputFile={pattern}", str(source),
    ], capture_output=True, text=True, timeout=180)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "Erreur Ghostscript").strip()
        raise RuntimeError(detail[-1000:])
    pages = sorted(pages_dir.glob("page-*.jpg"))
    return make_image_pdf(pages, dpi, pages_dir / "rasterized.pdf")


class Handler(BaseHTTPRequestHandler):
    server_version = "PDFSizer/1.0"

    def do_GET(self):
        route = urlparse(self.path).path
        if route == "/api/status":
            gs = shutil.which("gs") or shutil.which("gswin64c") or shutil.which("gswin32c")
            self.send_json(200, {"ghostscript": bool(gs)})
            return
        if route == "/" or route == "/index.html":
            data = (ROOT / "static" / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_error(404)

    def do_POST(self):
        if urlparse(self.path).path != "/api/compress":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_UPLOAD + 1024 * 1024:
                self.send_json(413, {"error": "Le fichier est vide ou dépasse la limite de 250 Mo."})
                return
            content_type = self.headers.get("Content-Type", "")
            boundary = content_type.split("boundary=", 1)[-1].encode()
            if not boundary:
                self.send_json(400, {"error": "Requête multipart invalide."})
                return
            body = self.rfile.read(length)
            fields = parse_multipart(body, boundary)
            filename, pdf = fields.get("file", (None, None))
            if not filename or not pdf or b"%PDF-" not in pdf[:1024]:
                self.send_json(400, {"error": "Choisissez un fichier PDF valide."})
                return
            mode = fields.get("mode", (None, b"standard"))[1].decode("utf-8", "ignore")
            if mode not in ("standard", "aggressive"):
                mode = "standard"
            tempdir = Path(tempfile.mkdtemp(prefix="pdf-sizer-job-"))
            source = tempdir / "source.pdf"
            source.write_bytes(pdf)
            try:
                result_path, result_size = compress_pdf(source, mode)
                output = result_path.read_bytes()
            finally:
                shutil.rmtree(tempdir, ignore_errors=True)

            original_name = Path(filename).name
            stem = original_name.rsplit(".", 1)[0]
            stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip(".-") or "document"
            escaped = stem + "-compresse.pdf"
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Length", str(len(output)))
            self.send_header("Content-Disposition", f'attachment; filename="{escaped}"')
            self.send_header("X-Original-Size", str(len(pdf)))
            self.send_header("X-Result-Size", str(result_size))
            self.send_header("Access-Control-Expose-Headers", "X-Original-Size, X-Result-Size, Content-Disposition")
            self.end_headers()
            self.wfile.write(output)
        except subprocess.TimeoutExpired:
            self.send_json(504, {"error": "La compression a dépassé 3 minutes. Essayez un fichier plus petit."})
        except Exception as exc:
            message = str(exc) or "Une erreur est survenue."
            status = 422 if message.startswith("Aucune compression") else 500
            self.send_json(status, {"error": message})

    def send_json(self, status, value):
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))


def parse_multipart(body: bytes, boundary: bytes):
    fields = {}
    for part in body.split(b"--" + boundary):
        if not part or part in (b"--\r\n", b"--"):
            continue
        part = part.strip(b"\r\n")
        if b"\r\n\r\n" not in part:
            continue
        headers, value = part.split(b"\r\n\r\n", 1)
        value = value.removesuffix(b"\r\n")
        disposition = next((h for h in headers.split(b"\r\n") if h.lower().startswith(b"content-disposition:")), b"")
        name = None
        filename = None
        for item in disposition.decode("utf-8", "replace").split(";"):
            item = item.strip()
            if item.startswith("name="):
                name = item[5:].strip('"')
            elif item.startswith("filename="):
                filename = item[9:].strip('"')
        if name:
            fields[name] = (filename, value)
    return fields


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}"
    print(f"PDF Sizer est disponible sur {url}")
    print("Arrêtez le serveur avec Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nFermeture de PDF Sizer.")
        server.server_close()
