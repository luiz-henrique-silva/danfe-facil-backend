import io
import re
import pymupdf
from app.config import get_settings

settings = get_settings()

PT_PER_MM = 72.0 / 25.4

CHAVE_RE = re.compile(r"\b\d{44}\b")
NF_RE = re.compile(r"NF\s*[:#]?\s*(\d[\d.,]*)", re.IGNORECASE)
PACK_RE = re.compile(r"Pack ID\s*[:#]?\s*(\d+)", re.IGNORECASE)
WARN_LOW_SCALE = 0.6

PAGE_SIZES = {
    "100x150": {"width_mm": 100.0, "height_mm": 150.0},
    "auto": {"width_mm": 0, "height_mm": 0},
    "a4": {"width_mm": 210.0, "height_mm": 297.0},
}
DEFAULT_PAGE_SIZE = "100x150"


class PdfProcessError(Exception):
    pass


_DANFE_HDR_RE = re.compile(
    r"saida|n[uú]mero|s[eé]rie|emiss[aã]o|chave de acesso|protocolo|autoriza",
    re.IGNORECASE,
)


def _is_danfe_page(page) -> bool:
    text = page.get_text("text").lower()
    return "danfe" in text or "chave de acesso" in text


def _danfe_header_bottom(page):
    """y final da faixa do cabeçalho da DANFE (saida/número/protocolo), ou 0."""
    bottom = 0.0
    d = page.get_text("dict")
    for b in d["blocks"]:
        if b["type"] != 0:
            continue
        for l in b["lines"]:
            if l["bbox"][1] > 60.0:
                continue
            txt = "".join(s["text"] for s in l["spans"]).strip()
            if txt and _DANFE_HDR_RE.search(txt):
                bottom = max(bottom, l["bbox"][3])
    return bottom


def _barcode_crop_rect(page):
    best = None
    for img in page.get_images(full=True):
        for r in page.get_image_rects(img[0]):
            if best is None or r.width > best.width:
                best = r
    if best is None:
        return None
    bottom = best.y1 + 15.0
    if bottom >= page.rect.height - 20.0:
        return None
    return pymupdf.Rect(0, 0, page.rect.width, bottom)


def _page_spec(src, page_no, compact_danfe):
    p = src[page_no]
    rect = p.rect
    clip = rect
    if compact_danfe and page_no % 2 == 1 and _is_danfe_page(p):
        y0 = 0.0
        hdr = _danfe_header_bottom(p)
        if hdr > 0:
            y0 = hdr + 2.0
        y1 = rect.height
        c = _barcode_crop_rect(p)
        if c is not None:
            y1 = c.y1
        if y1 > y0:
            clip = pymupdf.Rect(0, y0, rect.width, y1)
    return (page_no, rect, clip)


def _compose(data: bytes, width_mm=0, height_mm=0, compact_danfe=True):
    """Igual ao composer.py do desktop, mas trabalha com bytes."""
    src = pymupdf.open("pdf", data)
    out_buffer = io.BytesIO()
    try:
        page_count = src.page_count
        if page_count == 0:
            raise PdfProcessError("O PDF está vazio (não possui páginas).")

        used = page_count
        groups = [list(range(i, min(i + 2, used))) for i in range(0, used, 2)]
        if not groups:
            raise PdfProcessError("O PDF não possui páginas para processar.")

        out = pymupdf.open()
        scales = []
        for group in groups:
            specs = [_page_spec(src, pno, compact_danfe) for pno in group]

            max_w = max(r.width for _, r, _ in specs)
            total_h = sum(c.height for _, _, c in specs)

            auto = width_mm <= 0 or height_mm <= 0
            if auto:
                out_w = max_w
                out_h = max(total_h, 1.0)
                scale_x = 1.0
                scale_y = 1.0
            else:
                out_w = width_mm * PT_PER_MM
                out_h = height_mm * PT_PER_MM
                scale_x = out_w / max_w
                scale_y = out_h / total_h

            page = out.new_page(width=out_w, height=out_h)

            y = 0.0
            for pno, rect, clip in specs:
                w = rect.width * scale_x
                h = clip.height * scale_y
                x0 = (out_w - w) / 2.0
                page.show_pdf_page(
                    pymupdf.Rect(x0, y, x0 + w, y + h),
                    src,
                    pno,
                    clip=clip,
                    keep_proportion=False,
                )
                y += h
            scales.append(min(scale_x, scale_y))

        out.set_metadata(
            {
                "title": "DANFEpro - PDF processado",
                "producer": "DANFEpro SaaS",
                "creator": "DANFEpro",
            }
        )
        out.save(out_buffer, garbage=3, deflate=True)
        return used, len(groups), min(scales), out_buffer.getvalue()
    finally:
        src.close()


def _compose_convert(data: bytes, width_mm=100.0, height_mm=150.0):
    """Converte CADA página do PDF de entrada em UMA página de saída 10x15.

    Diferente do modo de unificação (que pareia 2 páginas em 1), aqui não há
    pareamento nem recorte de DANFE: cada página é escalada para preencher a
    etiqueta 100x150mm. Um PDF de 10 páginas gera 10 etiquetas.
    """
    src = pymupdf.open("pdf", data)
    out_buffer = io.BytesIO()
    try:
        page_count = src.page_count
        if page_count == 0:
            raise PdfProcessError("O PDF está vazio (não possui páginas).")

        if width_mm <= 0 or height_mm <= 0:
            width_mm, height_mm = 100.0, 150.0

        out_w = width_mm * PT_PER_MM
        out_h = height_mm * PT_PER_MM

        out = pymupdf.open()
        scales = []
        for pno in range(page_count):
            rect = src[pno].rect
            page = out.new_page(width=out_w, height=out_h)
            page.show_pdf_page(
                pymupdf.Rect(0, 0, out_w, out_h),
                src,
                pno,
                keep_proportion=False,
            )
            scales.append(min(out_w / rect.width, out_h / rect.height))

        out.set_metadata(
            {
                "title": "DANFEpro - PDF convertido",
                "producer": "DANFEpro SaaS",
                "creator": "DANFEpro",
            }
        )

        out.save(out_buffer, garbage=3, deflate=True)
        return page_count, page_count, min(scales), out_buffer.getvalue()
    finally:
        src.close()


def _extract_page_text(doc, page_no) -> str:
    return doc[page_no].get_text("text")


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _check_token(full_text, token) -> bool:
    return _normalize(token).lower() in _normalize(full_text).lower()


def _check_pair(src_text, out_text, pair_index) -> list:
    warnings = []
    for chave in set(CHAVE_RE.findall(src_text)):
        if chave not in out_text:
            warnings.append(
                f"Chave de acesso ausente no PDF gerado (pedido {pair_index + 1}): {chave}"
            )
    for nf in set(NF_RE.findall(src_text)):
        if not _check_token(out_text, nf):
            warnings.append(f"NF ausente no PDF gerado (pedido {pair_index + 1}): {nf}")
    for pack in set(PACK_RE.findall(src_text)):
        if pack not in out_text:
            warnings.append(f"Pack ID ausente no PDF gerado (pedido {pair_index + 1}): {pack}")
    return warnings


def _compare_integrity(input_data: bytes, output_data: bytes, used_pages: int, output_pages: int) -> list:
    warnings = []
    try:
        src_doc = pymupdf.open("pdf", input_data)
        out_doc = pymupdf.open("pdf", output_data)
        try:
            n_pairs = min(output_pages, (used_pages + 1) // 2)
            for i in range(n_pairs):
                p0 = i * 2
                src_text = _extract_page_text(src_doc, p0) if p0 < src_doc.page_count else ""
                if p0 + 1 < used_pages and p0 + 1 < src_doc.page_count:
                    src_text += "\n" + _extract_page_text(src_doc, p0 + 1)
                out_text = _extract_page_text(out_doc, i)
                if not out_text.strip():
                    warnings.append(
                        "Não foi possível extrair texto de segurança da página "
                        f"{i + 1} do PDF gerado."
                    )
                    continue
                warnings.extend(_check_pair(src_text, out_text, i))
        finally:
            src_doc.close()
            out_doc.close()
    except Exception as exc:
        warnings.append(f"Falha ao validar integridade: {exc}")
    return warnings


def _compare_integrity_convert(input_data: bytes, output_data: bytes) -> list:
    """Valida, página a página, que os dados da origem estão na etiqueta gerada."""
    warnings = []
    try:
        src_doc = pymupdf.open("pdf", input_data)
        out_doc = pymupdf.open("pdf", output_data)
        try:
            n = min(src_doc.page_count, out_doc.page_count)
            for i in range(n):
                src_text = _extract_page_text(src_doc, i)
                out_text = _extract_page_text(out_doc, i)
                if not out_text.strip():
                    warnings.append(
                        "Não foi possível extrair texto de segurança da página "
                        f"{i + 1} do PDF gerado."
                    )
                    continue
                warnings.extend(_check_pair(src_text, out_text, i))
        finally:
            src_doc.close()
            out_doc.close()
    except Exception as exc:
        warnings.append(f"Falha ao validar integridade: {exc}")
    return warnings


def process_pdf(
    data: bytes, page_size: str = DEFAULT_PAGE_SIZE, mode: str = "unify"
) -> dict:
    """Processa os bytes de um PDF e retorna dict com resultado + validações.

    mode="unify"   -> pareia etiqueta + DANFE (2 páginas em 1)
    mode="convert" -> cada página vira uma etiqueta 100x150mm
    """
    warnings = []
    try:
        doc = pymupdf.open("pdf", data)
        page_count = doc.page_count
        doc.close()
    except Exception:
        raise PdfProcessError("Arquivo inválido. Envie o PDF gerado pela plataforma de e-commerce.")

    if page_count == 0:
        raise PdfProcessError("O PDF está vazio (não possui páginas).")

    size = PAGE_SIZES.get(page_size, PAGE_SIZES[DEFAULT_PAGE_SIZE])

    if mode == "convert":
        try:
            used, output_pages, scale, output_data = _compose_convert(
                data, size["width_mm"], size["height_mm"]
            )
        except PdfProcessError:
            raise
        except Exception as exc:
            raise PdfProcessError(f"Erro ao processar o PDF: {exc}")

        warnings.extend(_compare_integrity_convert(data, output_data))

        if scale < WARN_LOW_SCALE:
            warnings.append(
                f"Para caber na etiqueta, o conteúdo foi reduzido a "
                f"{scale * 100:.0f}% do tamanho original. "
                "Se houver dificuldade para ler o código de barras, imprima em A4."
            )

        return {
            "ok": True,
            "output_data": output_data,
            "pages_used": used,
            "pages_generated": output_pages,
            "scale": scale,
            "warnings": warnings,
            "mode": "convert",
        }

    try:
        used, output_pages, scale, output_data = _compose(
            data, size["width_mm"], size["height_mm"]
        )
    except PdfProcessError:
        raise
    except Exception as exc:
        raise PdfProcessError(f"Erro ao processar o PDF: {exc}")

    if page_count == 1:
        warnings.append(
            "O PDF possui apenas 1 página (não foi encontrada a página 2 com o DANFE "
            "Simplificado). O conteúdo disponível foi copiado sem alterações."
        )

    warnings.extend(_compare_integrity(data, output_data, used, output_pages))

    if scale < WARN_LOW_SCALE:
        warnings.append(
            f"Para caber na página escolhida, o conteúdo foi reduzido a "
            f"{scale * 100:.0f}% do tamanho original. "
            "Se houver dificuldade para ler o código de barras, imprima em A4."
        )

    return {
        "ok": True,
        "output_data": output_data,
        "pages_used": used,
        "pages_generated": output_pages,
        "scale": scale,
        "warnings": warnings,
        "mode": "unify",
    }