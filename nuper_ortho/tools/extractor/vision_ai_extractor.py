import base64
import importlib.util
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple

CROP_VLM_SYSTEM_PROMPT = """You are a metrology CMM expert verifying a high-resolution cropped region of an engineering drawing.
Identify the exact text, dimension type, nominal, tolerances, and whether it is a parenthesized reference dimension like (53,9) or a standard/thread note like ASME B1.13M.
Return pure JSON only:
{
  "raw_text": "string",
  "type": "DIAMETER | RADIUS | LINEAR | THREAD | GDT | REFERENCE | STANDARD_NOTE | TITLE_BLOCK",
  "nominal": 0.0,
  "upper_tol": "",
  "lower_tol": "",
  "is_reference": false,
  "is_standard_note": false,
  "thread_spec": "",
  "gdt": ""
}"""


def get_ocr_vlm_backend_status() -> Dict[str, Any]:
    torch_cuda = False
    if importlib.util.find_spec("torch") is not None:
        try:
            import torch
            torch_cuda = bool(torch.cuda.is_available())
        except Exception:
            torch_cuda = False
    return {
        "docling": importlib.util.find_spec("docling") is not None,
        "edocr2": importlib.util.find_spec("edocr2") is not None,
        "paddleocr_vl": importlib.util.find_spec("paddleocr") is not None or importlib.util.find_spec("transformers") is not None,
        "rapidocr": importlib.util.find_spec("rapidocr_onnxruntime") is not None or importlib.util.find_spec("rapidocr") is not None,
        "torch_cuda": torch_cuda,
    }

VLM_SYSTEM_PROMPT = """You are a metrology CMM expert analyzing an engineering technical drawing.
Extract all dimensions, tolerances, datums, and title block info as strict JSON.
JSON format:
{
  "title_block": {
    "part_number": "string or empty",
    "drawing_number": "string or empty",
    "material": "string or empty",
    "general_tolerance": "string or empty"
  },
  "datums": ["A", "B", ...],
  "dimensions": [
    {
      "type": "DIAMETER | RADIUS | LINEAR | THREAD | GDT",
      "nominal": 0.0,
      "nominal_str": "e.g. Ø25 H7 or 50 ±0.1",
      "upper_tol": "e.g. +0.021 or empty",
      "lower_tol": "e.g. 0.0 or empty",
      "gdt": "e.g. ⌖ 0.05 | A | B or empty",
      "datum_reference": "e.g. [A] or empty",
      "bbox": [ymin, xmin, ymax, xmax]
    }
  ]
}
Return only pure JSON. No markdown fences. No commentary."""


def sanitize_engineering_ocr_tokens(token: str) -> str:
    if not token:
        return ""
    t = token.strip()
    t = re.sub(r"^\s*0/([0-9])", r"Ø\1", t)
    t = re.sub(r"^\s*[OQ]([0-9])", r"Ø\1", t)
    t = re.sub(r"(\s+)[OQ]([0-9])", r"\1Ø\2", t)

    t = t.replace("+-", "±").replace("+/-", "±").replace(r"+\-", "±")

    def replace_substitutions(m):
        full = m.group(0)
        full = re.sub(r"(?<=[0-9\.])[lI|](?=[0-9\.])", "1", full)
        full = re.sub(r"(?<=[0-9\.])[S](?=[0-9\.])", "5", full)
        full = re.sub(r"(?<=[0-9\.])[B](?=[0-9\.])", "8", full)
        full = re.sub(r"(?<=[0-9\.])[Z](?=[0-9\.])", "2", full)
        full = re.sub(r"(?<=[0-9])[lI|]$", "1", full)
        full = re.sub(r"(?<=[0-9])[S]$", "5", full)
        full = re.sub(r"(?<=[0-9])[B]$", "8", full)
        full = re.sub(r"(?<=[0-9])[Z]$", "2", full)
        full = re.sub(r"^[lI|](?=[0-9])", "1", full)
        full = re.sub(r"^[S](?=[0-9])", "5", full)
        full = re.sub(r"^[B](?=[0-9])", "8", full)
        full = re.sub(r"^[Z](?=[0-9])", "2", full)
        return full

    t = re.sub(r"\b[0-9A-Za-z\.\-\+|]+\b", replace_substitutions, t)
    t = re.sub(r"(?<=[xX])[lI|](?=\.)", "1", t)
    t = re.sub(r"(?<=[xX])[lI|](?=[A-Za-z0-9])", "1", t)
    t = re.sub(r"\.Z\b", ".2", t)
    t = re.sub(r"\.S\b", ".5", t)
    t = re.sub(r"\.B\b", ".8", t)
    t = re.sub(r"\.l\b", ".1", t)
    return t


def render_pdf_page_to_base64(pdf_path: str, page_num: int = 1, dpi: int = 150) -> Optional[Tuple[str, int, int]]:
    try:
        import pymupdf
        doc = pymupdf.open(pdf_path)
    except Exception:
        try:
            import fitz
            doc = fitz.open(pdf_path)
        except Exception:
            return None

    try:
        if page_num < 1 or page_num > len(doc):
            return None
        page = doc[page_num - 1]
        pix = page.get_pixmap(dpi=dpi)
        img_bytes = pix.tobytes("png")
        b64 = base64.b64encode(img_bytes).decode("utf-8")
        return b64, pix.width, pix.height
    except Exception:
        return None
    finally:
        doc.close()


def query_ollama_tags(ollama_url: str = "http://localhost:11434", timeout_s: float = 0.5) -> List[str]:
    url = f"{ollama_url.rstrip('/')}/api/tags"
    req = urllib.request.Request(url, headers={"User-Agent": "NuperOrtho/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            models = data.get("models", [])
            return [m.get("name", "") for m in models if m.get("name")]
    except Exception:
        return []


def select_best_vision_model(available_models: List[str]) -> Optional[str]:
    priority_keywords = [
        "qwen2.5vl:7b",
        "qwen2.5-vl:7b",
        "moondream",
        "qwen2.5vl:3b",
        "qwen2.5vl",
        "qwen2.5-vl:3b",
        "qwen2.5-vl",
        "llama3.2-vision",
        "minicpm-v",
        "vl"
    ]
    for kw in priority_keywords:
        for model in available_models:
            if kw in model.lower():
                return model
    return None


def build_few_shot_system_prompt(db_path: Optional[str] = None) -> str:
    base_prompt = VLM_SYSTEM_PROMPT
    corrections: List[Dict[str, Any]] = []
    try:
        from extractor.active_learning_engine import ActiveLearningMatcher
        corrections = ActiveLearningMatcher(db_path).get_recent_parsing_corrections(limit=8)
    except Exception:
        try:
            from tools.extractor.active_learning_engine import ActiveLearningMatcher
            corrections = ActiveLearningMatcher(db_path).get_recent_parsing_corrections(limit=8)
        except Exception:
            corrections = []

    if not corrections:
        return base_prompt

    lines = [
        base_prompt,
        "",
        "ENGINEER VERIFIED FEW-SHOT PARSING CORRECTIONS (FOLLOW STRICTLY):",
    ]
    import json as _json
    for idx, corr in enumerate(corrections, start=1):
        raw_t = str(corr.get("raw_ocr_text") or corr.get("raw_text") or "").strip()
        corr_obj = corr.get("corrected_json")
        if corr_obj is None and "corrected_nominal" in corr:
            corr_obj = {
                "nominal": corr.get("corrected_nominal"),
                "upper_tol": corr.get("corrected_upper_tol", ""),
                "lower_tol": corr.get("corrected_lower_tol", ""),
                "type": corr.get("corrected_type", "LINEAR"),
            }
        corr_str = _json.dumps(corr_obj, ensure_ascii=False) if corr_obj is not None else "{}"
        if raw_t:
            lines.append(f"Example {idx}: input '{raw_t}' -> {corr_str}")
    return "\n".join(lines)


def check_local_ollama_status(
    ollama_url: str = "http://127.0.0.1:11434",
    timeout_s: float = 0.8,
    verify_generate: bool = True,
) -> Dict[str, Any]:
    import json as _json
    import urllib.request as _req

    base = ollama_url.rstrip("/")
    models: List[str] = []
    tags_ok = False
    generate_ok = False
    try:
        req = _req.Request(f"{base}/api/tags", method="GET")
        with _req.urlopen(req, timeout=timeout_s) as resp:
            if getattr(resp, "status", 200) == 200:
                payload = _json.loads(resp.read().decode("utf-8"))
                models = [str(m.get("name")) for m in payload.get("models", []) if m.get("name")]
                tags_ok = True
    except Exception:
        tags_ok = False

    preferred_models = [
        "qwen2.5-vl:7b",
        "qwen2.5vl:7b",
        "qwen2.5vl:3b",
        "qwen2.5-coder:7b",
        "llama3.2-vision:latest",
        "moondream:latest",
    ]
    selected_model = select_best_vision_model(models)
    if selected_model is None:
        for cand in preferred_models:
            if cand in models:
                selected_model = cand
                break
    if selected_model is None and models:
        selected_model = models[0]

    if tags_ok and verify_generate and selected_model:
        try:
            gen_body = _json.dumps({"model": selected_model, "stream": False, "keep_alive": "5m"}).encode("utf-8")
            gen_req = _req.Request(
                f"{base}/api/generate",
                data=gen_body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _req.urlopen(gen_req, timeout=max(timeout_s, 1.2)) as resp:
                generate_ok = getattr(resp, "status", 200) == 200
        except Exception:
            generate_ok = False

    active = tags_ok and len(models) > 0
    return {
        "active": active,
        "tags_reachable": tags_ok,
        "generate_ready": generate_ok,
        "models": models,
        "selected_model": selected_model,
        "status_label": "GPU: Aktif | Yerel AI + Öğrenen Motor" if active else "Yerel AI Çevrimdışı | Kural Motoru + Öğrenen Motor",
    }


def call_ollama_vision(
    b64_image: str,
    model: str,
    ollama_url: str = "http://localhost:11434",
    timeout_s: float = 4.2
) -> Optional[Dict[str, Any]]:
    endpoint = f"{ollama_url.rstrip('/')}/api/generate"
    payload = {
        "model": model,
        "prompt": build_few_shot_system_prompt(),
        "images": [b64_image],
        "stream": False,
        "format": "json",
        "options": {
            "temperature": 0.1,
            "num_predict": 1024
        }
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(endpoint, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            content = raw.get("response", "")
            return parse_json_safely(content)
    except Exception:
        return None


def call_cloud_vlm(
    b64_image: str,
    api_key: str,
    endpoint: str = "https://openrouter.ai/api/v1/chat/completions",
    model: str = "google/gemini-2.0-flash-exp:free",
    timeout_s: float = 4.2
) -> Optional[Dict[str, Any]]:
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": VLM_SYSTEM_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64_image}"}
                    }
                ]
            }
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
        "max_tokens": 1500
    }
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}"
    }
    req = urllib.request.Request(endpoint, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices", [])
            if not choices:
                return None
            msg_content = choices[0].get("message", {}).get("content", "")
            return parse_json_safely(msg_content)
    except Exception:
        return None


def parse_json_safely(content: str) -> Optional[Dict[str, Any]]:
    if not content:
        return None
    cleaned = content.strip()
    match = re.search(r"(\{.*\})", cleaned, re.DOTALL)
    if match:
        cleaned = match.group(1)
    try:
        return json.loads(cleaned)
    except Exception:
        return None


def normalize_ai_dimensions(
    raw_dims: List[Dict[str, Any]],
    page_num: int,
    method_name: str
) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    seen = set()

    for item in raw_dims:
        try:
            nominal = float(item.get("nominal", 0.0))
        except (ValueError, TypeError):
            continue

        if nominal <= 0.0 or nominal > 10000.0:
            continue

        raw_type = str(item.get("type", "LINEAR")).upper()
        if "DIA" in raw_type or "HOLE" in raw_type or "Ø" in str(item.get("nominal_str", "")):
            dim_type = "DIAMETER"
            type_label = "Silindirik Çap / Delik"
            icon = "⭕"
        elif "RAD" in raw_type or "R" in str(item.get("nominal_str", "")).upper():
            dim_type = "RADIUS"
            type_label = "Kavis / Yarıçap (Fillet/Round)"
            icon = "📐"
        elif "THREAD" in raw_type or "M" in str(item.get("nominal_str", "")).upper():
            dim_type = "THREAD"
            type_label = "Vida / Diş (Thread Callout)"
            icon = "🧵"
        else:
            dim_type = "LINEAR"
            type_label = "Doğrusal Boyut"
            icon = "📏"

        upper_tol = str(item.get("upper_tol", "")).strip()
        lower_tol = str(item.get("lower_tol", "")).strip()
        nom_str = str(item.get("nominal_str", "")).strip() or str(nominal)

        dedup_key = f"{page_num}_{dim_type}_{nominal}_{upper_tol}_{lower_tol}"
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        bbox = item.get("bbox")
        if not isinstance(bbox, list) or len(bbox) != 4:
            bbox = [0.0, 0.0, 0.0, 0.0]
        else:
            bbox = [round(float(c), 1) for c in bbox]

        normalized.append({
            "id": len(normalized) + 1,
            "balloon": f"#{len(normalized) + 1}",
            "page": page_num,
            "type": dim_type,
            "type_label": type_label,
            "icon": icon,
            "nominal": nominal,
            "nominal_str": nom_str,
            "upper_tol": upper_tol,
            "lower_tol": lower_tol,
            "measured": "",
            "deviation": "",
            "status": "UNMEASURED",
            "verification": "PARSED",
            "feature_key": f"feat_{str(nominal).replace('.', '_')}_{len(normalized) + 1}",
            "gdt": str(item.get("gdt", "")).strip(),
            "datum_reference": str(item.get("datum_reference", "")).strip(),
            "op": "OP10",
            "op_reason": "AI yerel model tarafından çıkarıldı.",
            "bbox": bbox,
            "provenance": {
                "source_sha256": "",
                "page": page_num,
                "bbox": bbox,
                "method": method_name,
                "extractor_version": "1.0.0"
            }
        })

    return normalized


def run_local_or_hybrid_ai_extraction(
    pdf_path: str,
    max_duration_seconds: float = 4.8
) -> Optional[Dict[str, Any]]:
    start_time = time.time()
    rendered = render_pdf_page_to_base64(pdf_path, page_num=1, dpi=150)
    if not rendered:
        return None

    b64_image, _, _ = rendered
    elapsed = time.time() - start_time
    time_left = max(0.5, max_duration_seconds - elapsed)

    ollama_url = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    available_models = query_ollama_tags(ollama_url, timeout_s=0.4)
    best_model = select_best_vision_model(available_models)

    raw_result = None
    engine_used = "none"

    if best_model:
        raw_result = call_ollama_vision(
            b64_image=b64_image,
            model=best_model,
            ollama_url=ollama_url,
            timeout_s=time_left
        )
        if raw_result:
            engine_used = f"ollama_{best_model}"

    if not raw_result:
        cloud_api_key = os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENAI_API_KEY")
        if cloud_api_key:
            time_left_cloud = max(0.5, max_duration_seconds - (time.time() - start_time))
            raw_result = call_cloud_vlm(
                b64_image=b64_image,
                api_key=cloud_api_key,
                timeout_s=time_left_cloud
            )
            if raw_result:
                engine_used = "cloud_vlm"

    if not raw_result or not isinstance(raw_result, dict):
        return None

    raw_dims = raw_result.get("dimensions", [])
    normalized_dims = normalize_ai_dimensions(raw_dims, page_num=1, method_name=engine_used)

    title_block = raw_result.get("title_block", {})
    if not isinstance(title_block, dict):
        title_block = {}

    datums = raw_result.get("datums", [])
    if not isinstance(datums, list):
        datums = []

    return {
        "success": True,
        "engine": engine_used,
        "duration_seconds": round(time.time() - start_time, 3),
        "title_block": {
            "part_number": str(title_block.get("part_number", "")),
            "drawing_number": str(title_block.get("drawing_number", "")),
            "material": str(title_block.get("material", "")),
            "hardness": "",
            "roughness": "",
            "general_tolerance": str(title_block.get("general_tolerance", ""))
        },
        "datums": [str(d) for d in datums if str(d).strip()],
        "dimensions": normalized_dims
    }


def render_pdf_crop_to_base64(
    pdf_path: str,
    bbox: Sequence[float],
    page_num: int = 1,
    dpi: int = 300,
    pad_pt: float = 6.0,
) -> Optional[Tuple[str, int, int]]:
    if not pdf_path or not os.path.exists(pdf_path) or len(bbox) < 4:
        return None
    try:
        import pymupdf
        doc = pymupdf.open(pdf_path)
    except Exception:
        return None

    try:
        if page_num < 1 or page_num > len(doc):
            return None
        page = doc[page_num - 1]
        rect = page.rect
        x0 = max(rect.x0, float(bbox[0]) - pad_pt)
        y0 = max(rect.y0, float(bbox[1]) - pad_pt)
        x1 = min(rect.x1, float(bbox[2]) + pad_pt)
        y1 = min(rect.y1, float(bbox[3]) + pad_pt)
        if x1 <= x0 or y1 <= y0:
            return None
        clip_rect = pymupdf.Rect(x0, y0, x1, y1)
        pix = page.get_pixmap(dpi=dpi, clip=clip_rect)
        b64 = base64.b64encode(pix.tobytes("png")).decode("utf-8")
        return b64, pix.width, pix.height
    except Exception:
        return None
    finally:
        doc.close()


def parse_engineering_crop_context(raw_text: str) -> Dict[str, Any]:
    raw_stripped = re.sub(r"(?<=\d),(?=\d)", ".", (raw_text or "").strip())
    is_standard_note = bool(
        re.search(
            r"\b(ASME\s*B[\d\.M]+|ISO\s*\d+|DIN\s*\d+|ASTM\s*[A-Z\d]+|MIL-STD[-\d]+)\b",
            raw_stripped,
            re.I,
        )
    )
    if is_standard_note:
        norm = raw_stripped
    else:
        cleaned = sanitize_engineering_ocr_tokens(raw_stripped)
        norm = re.sub(r"(?<=\d),(?=\d)", ".", cleaned).strip()

    is_reference = bool(re.match(r"^\(\s*[^()]+\s*\)$", norm))

    inner = norm[1:-1].strip() if is_reference else norm
    upper_tol = ""
    lower_tol = ""

    pm_m = re.search(r"±\s*([0-9]+(?:\.[0-9]+)?)", inner)
    if pm_m:
        tol_v = pm_m.group(1)
        upper_tol = f"+{tol_v}"
        lower_tol = f"-{tol_v}"
    else:
        asym_m = re.search(r"([+\-]\s*[0-9]+(?:\.[0-9]+)?)\s*/\s*([+\-]?\s*[0-9]+(?:\.[0-9]+)?)", inner)
        if asym_m:
            upper_tol = asym_m.group(1).replace(" ", "")
            lower_tol = asym_m.group(2).replace(" ", "")

    nominal = 0.0
    if not is_standard_note:
        nom_m = re.search(r"(?:[Ø\u00d8R]|M)?\s*([0-9]+(?:\.[0-9]+)?)", inner)
        if nom_m:
            try:
                nominal = float(nom_m.group(1))
            except ValueError:
                nominal = 0.0

    thread_spec = ""
    thread_m = re.search(r"\b(M\s*\d+(?:\.\d+)?(?:\s*[xX]\s*\d+(?:\.\d+)?)?(?:-\d+[gGhH])?|#\d+-\d+\s*UN[CF])\b", inner)

    if is_standard_note:
        dim_type = "STANDARD_NOTE"
    elif is_reference:
        dim_type = "REFERENCE"
    elif thread_m:
        dim_type = "THREAD"
        thread_spec = thread_m.group(1)
    elif "Ø" in inner or "\u00d8" in inner or "DIA" in inner.upper():
        dim_type = "DIAMETER"
    elif re.search(r"\bR\s*[0-9]", inner):
        dim_type = "RADIUS"
    elif any(sym in inner for sym in ("⌖", "⊥", "∥", "▱", "⌒", "◎")):
        dim_type = "GDT"
    else:
        dim_type = "LINEAR"

    return {
        "raw_text": raw_text,
        "normalized_text": norm,
        "type": dim_type,
        "nominal": nominal,
        "upper_tol": upper_tol,
        "lower_tol": lower_tol,
        "is_reference": is_reference,
        "is_standard_note": is_standard_note,
        "thread_spec": thread_spec,
    }


def call_ollama_crop_vision(
    b64_image: str,
    model: str,
    ollama_url: str = "http://localhost:11434",
    timeout_s: float = 3.5,
) -> Optional[Dict[str, Any]]:
    endpoint = f"{ollama_url.rstrip('/')}/api/generate"
    payload = {
        "model": model,
        "prompt": CROP_VLM_SYSTEM_PROMPT,
        "images": [b64_image],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.0, "num_predict": 256},
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(endpoint, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            return parse_json_safely(raw.get("response", ""))
    except Exception:
        return None


def verify_cropped_regions_with_vlm(
    pdf_path: str,
    crop_bboxes: List[List[float]],
    title_block_bbox: Optional[List[float]] = None,
    page_num: int = 1,
    dpi: int = 300,
    ollama_url: Optional[str] = None,
    max_crops: int = 12,
    timeout_per_crop_s: float = 3.5,
) -> Dict[str, Any]:
    host = ollama_url or os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    available = query_ollama_tags(host, timeout_s=0.4)
    model = select_best_vision_model(available)

    verified_crops: List[Dict[str, Any]] = []
    reference_dimensions: List[Dict[str, Any]] = []
    standard_notes: List[Dict[str, Any]] = []
    title_block_result: Dict[str, Any] = {}

    if not model:
        return {
            "success": False,
            "engine": "none",
            "verified_crops": verified_crops,
            "reference_dimensions": reference_dimensions,
            "standard_notes": standard_notes,
            "title_block": title_block_result,
        }

    if title_block_bbox and len(title_block_bbox) >= 4:
        tb_crop = render_pdf_crop_to_base64(pdf_path, title_block_bbox, page_num=page_num, dpi=dpi)
        if tb_crop:
            tb_res = call_ollama_crop_vision(tb_crop[0], model=model, ollama_url=host, timeout_s=timeout_per_crop_s)
            if isinstance(tb_res, dict):
                title_block_result = tb_res

    for bbox in crop_bboxes[:max_crops]:
        rendered = render_pdf_crop_to_base64(pdf_path, bbox, page_num=page_num, dpi=dpi)
        if not rendered:
            continue
        raw_res = call_ollama_crop_vision(rendered[0], model=model, ollama_url=host, timeout_s=timeout_per_crop_s)
        if not isinstance(raw_res, dict):
            continue
        raw_txt = str(raw_res.get("raw_text") or "").strip()
        ctx = parse_engineering_crop_context(raw_txt) if raw_txt else {}

        is_ref = bool(raw_res.get("is_reference")) or bool(ctx.get("is_reference"))
        is_std = bool(raw_res.get("is_standard_note")) or bool(ctx.get("is_standard_note"))
        nominal_val = ctx.get("nominal") or raw_res.get("nominal") or 0.0
        try:
            nominal_f = float(nominal_val)
        except (TypeError, ValueError):
            nominal_f = 0.0

        item = {
            "bbox": [round(float(c), 2) for c in bbox[:4]],
            "raw_text": raw_txt,
            "normalized_text": ctx.get("normalized_text", raw_txt),
            "type": ctx.get("type") or str(raw_res.get("type") or "LINEAR").upper(),
            "nominal": nominal_f,
            "upper_tol": ctx.get("upper_tol") or str(raw_res.get("upper_tol") or ""),
            "lower_tol": ctx.get("lower_tol") or str(raw_res.get("lower_tol") or ""),
            "is_reference": is_ref,
            "is_standard_note": is_std,
            "thread_spec": ctx.get("thread_spec") or str(raw_res.get("thread_spec") or ""),
            "gdt": str(raw_res.get("gdt") or ""),
        }
        if is_std:
            standard_notes.append(item)
        elif is_ref:
            reference_dimensions.append(item)
        else:
            verified_crops.append(item)

    return {
        "success": True,
        "engine": f"ollama_{model}",
        "verified_crops": verified_crops,
        "reference_dimensions": reference_dimensions,
        "standard_notes": standard_notes,
        "title_block": title_block_result,
    }


def run_paddleocr_vl_on_image(
    image_bytes: bytes,
    model_id: str = "PaddlePaddle/PaddleOCR-VL",
    allow_download: bool = False,
) -> Optional[Dict[str, Any]]:
    if not image_bytes:
        return None

    if importlib.util.find_spec("paddleocr") is not None:
        try:
            import numpy as np
            from PIL import Image
            import paddleocr

            if hasattr(paddleocr, "PaddleOCRVL"):
                pipeline = paddleocr.PaddleOCRVL()
                img = np.array(Image.open(io.BytesIO(image_bytes)).convert("RGB"))
                out = pipeline.predict(img)
                texts = [str(r) for r in (out or []) if str(r).strip()]
                raw_txt = " ".join(texts).strip()
                if raw_txt:
                    return {
                        "raw_text": raw_txt,
                        "text": sanitize_engineering_ocr_tokens(raw_txt),
                        "engine": "paddleocr_vl",
                        "confidence": 0.96,
                    }
        except Exception:
            pass

    if importlib.util.find_spec("transformers") is not None and importlib.util.find_spec("torch") is not None:
        try:
            import torch
            from PIL import Image
            from transformers import AutoModelForImageTextToText, AutoProcessor

            device = "cuda" if torch.cuda.is_available() else "cpu"
            processor = AutoProcessor.from_pretrained(model_id, local_files_only=not allow_download)
            model = AutoModelForImageTextToText.from_pretrained(
                model_id,
                local_files_only=not allow_download,
            ).to(device)
            image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
            inputs = processor(images=image, text="OCR:", return_tensors="pt").to(device)
            generated_ids = model.generate(**inputs, max_new_tokens=64)
            raw_txt = processor.batch_decode(generated_ids, skip_special_tokens=True)[0].strip()
            if raw_txt:
                return {
                    "raw_text": raw_txt,
                    "text": sanitize_engineering_ocr_tokens(raw_txt),
                    "engine": "paddleocr_vl",
                    "confidence": 0.95,
                }
        except Exception:
            return None
    return None


def run_crop_ocr_with_fallback(
    image_bytes: bytes,
    allow_download: bool = False,
) -> Dict[str, Any]:
    paddle_res = run_paddleocr_vl_on_image(image_bytes, allow_download=allow_download)
    if paddle_res and paddle_res.get("text"):
        return paddle_res

    try:
        from rapidocr_onnxruntime import RapidOCR
        ocr = RapidOCR()
        res, _ = ocr(image_bytes)
        if res:
            raw_parts = [str(item[1]).strip() for item in res if len(item) >= 2 and str(item[1]).strip()]
            scores = [float(item[2]) for item in res if len(item) >= 3 and isinstance(item[2], (int, float))]
            raw_txt = " ".join(raw_parts).strip()
            clean_txt = sanitize_engineering_ocr_tokens(raw_txt.replace("\ufffd", "±").replace("@", "Ø"))
            avg_conf = round(sum(scores) / len(scores), 4) if scores else 0.85
            return {
                "raw_text": raw_txt,
                "text": clean_txt,
                "engine": "rapidocr",
                "confidence": avg_conf,
            }
    except Exception:
        pass

    return {
        "raw_text": "",
        "text": "",
        "engine": "none",
        "confidence": 0.0,
    }
