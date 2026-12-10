
import os
import sys
import argparse
import instaloader
import cv2
import numpy as np
from moviepy import VideoFileClip
import pandas as pd
from groq import Groq
from dotenv import load_dotenv
import shutil
import json
from sarvamai import SarvamAI
import re
import pytesseract
import datetime
import base64
import concurrent.futures
import time
import html

# ReportLab imports for PDF generation
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether, Image as RLImage
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.graphics.shapes import Drawing, Circle, Rect, String, Line, Wedge
from PIL import Image as PILImage

pytesseract.pytesseract.tesseract_cmd = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)
load_dotenv()

sys.stdout.reconfigure(encoding='utf-8')

GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
SARVAM_API_KEY = os.environ.get("SARVAM_API_KEY")
INSTAGRAM_USERNAME = os.environ.get("INSTAGRAM_USERNAME")
INSTAGRAM_PASSWORD = os.environ.get("INSTAGRAM_PASSWORD")

# TEXT_MODEL = "llama-3.3-70b-versatile"
TEXT_MODEL = "openai/gpt-oss-120b"
VISION_MODEL = "qwen/qwen3.6-27b"

# ==========================================================
# UTILITY — JSON parsing & token usage
# ==========================================================

def parse_json_from_text(text):
    """Robust JSON extraction from LLM responses."""
    if isinstance(text, dict):
        return text
    if not text:
        return {}

    text = text.strip()
    text = re.sub(r"^```json", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^```", "", text)
    text = re.sub(r"```$", "", text)

    try:
        return json.loads(text)
    except Exception:
        pass

    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except Exception:
            pass

    return {}


def get_token_usage(response):
    usage = getattr(response, "usage", None)
    if not usage:
        return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    return {
        "input_tokens": getattr(usage, "prompt_tokens", 0),
        "output_tokens": getattr(usage, "completion_tokens", 0),
        "total_tokens": getattr(usage, "total_tokens", 0),
    }


def zero_usage():
    return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


# ==========================================================
# SAFE CHAT COMPLETION WRAPPER (Handles TPD/TPM Limits)
# ==========================================================

def safe_chat_completion(client, messages, response_format=None, is_vision=False):
    """
    Call Groq API safely with retries, exponential backoff, and fallback models.
    """
    # models_to_try = [VISION_MODEL, "meta-llama/llama-4-scout-17b-16e-instruct"] if is_vision else [TEXT_MODEL, "meta-llama/llama-4-scout-17b-16e-instruct", "qwen/qwen3.6-27b"]
    models_to_try = [VISION_MODEL] if is_vision else [TEXT_MODEL]
    
    last_exception = None
    for model in models_to_try:
        for attempt in range(4):
            try:
                kwargs = {
                    "messages": messages,
                    "model": model,
                    "temperature": 0.1
                }
                if response_format:
                    kwargs["response_format"] = response_format
                
                response = client.chat.completions.create(**kwargs)
                return response, model
            except Exception as e:
                last_exception = e
                err_msg = str(e).lower()
                
                # Check for daily limit reached (TPD) - we check for " per day" or " daily " to avoid matching "today" or "yesterday"
                is_daily_limit = ("tokens per day" in err_msg or "tpd" in err_msg or 
                                  "daily limit" in err_msg or ("rate limit" in err_msg and (" per day" in err_msg or " daily " in err_msg)))
                
                if is_daily_limit:
                    print(f"\n[Daily limit reached for {model}. Switching model...]")
                    break  # Break inner attempt loop to try next model in models_to_try
                
                sleep_time = 3.0 * (attempt + 1)
                if "rate limit" in err_msg or "429" in err_msg:
                    match = re.search(r"try again in (\d+\.?\d*)s", err_msg)
                    if match:
                        sleep_time = float(match.group(1)) + 1.5
                    else:
                        sleep_time = 15.0
                print(f"Error calling {model} (attempt {attempt+1}): {e}. Sleeping for {sleep_time:.2f}s...")
                time.sleep(sleep_time)
                
    raise RuntimeError(f"All models and retry attempts failed to complete the API call. Last error: {last_exception}")


# ==========================================================
# GUIDELINES LOADERS
# ==========================================================

def get_guidelines(excel_path=r"C:\Users\admin\Downloads\Book1 (2).xlsx", sheet_name="Sheet2"):
    """Load general content guidelines from Book1.xlsx."""
    try:
        df = pd.read_excel(excel_path, sheet_name=sheet_name)
        guidelines = df.iloc[:, 0].dropna().tolist()
        return "\n".join([f"{i+1}. {rule}" for i, rule in enumerate(guidelines)])
    except Exception as e:
        print(f"Error reading guidelines: {e}")
        return ""


def get_marketing_legal_rules(excel_path=r"C:\Users\admin\Downloads\Marketing Legal Product Rulebook.xlsx", product_npd=None, sheet_name=None):
    """
    Load product-specific mandatory rules from Marketing Legal.xlsx.
    Only rows where IsMandatory == 'Yes' are returned.
    """
    if not os.path.exists(excel_path):
        print(f"Error: {excel_path} not found.")
        return []
    try:
        # Read from specific sheet if provided, otherwise default sheet
        if sheet_name:
            df = pd.read_excel(excel_path, sheet_name=sheet_name)
        else:
            df = pd.read_excel(excel_path)
        df.columns = df.columns.str.strip()

        # Try both column name variations
        npd_col = None
        for col in ['Product and NPD', 'Product/NPD']:
            if col in df.columns:
                npd_col = col
                break

        if not npd_col:
            raise ValueError(f"Required column 'Product and NPD' or 'Product/NPD' missing from {excel_path}.")

        required_cols = [npd_col, 'Claims', 'Acceptance Criteria', 'IsMandatory']
        for col in required_cols:
            if col not in df.columns:
                raise ValueError(f"Required column '{col}' missing from {excel_path}.")

        df[npd_col] = df[npd_col].ffill()

        if product_npd:
            df = df[df[npd_col].astype(str).str.strip().str.lower() == product_npd.strip().lower()]

        # Only mandatory rows
        df_mandatory = df[df['IsMandatory'].astype(str).str.strip().str.lower() == 'yes']

        rules = []
        for _, row in df_mandatory.iterrows():
            usage_instr = ""
            if 'Usage Instructions' in df.columns and pd.notna(row['Usage Instructions']):
                usage_instr = str(row['Usage Instructions']).strip()

            rules.append({
                'claim': str(row['Claims']).strip(),
                'criteria': str(row['Acceptance Criteria']).strip(),
                'usage_instructions': usage_instr,
                'is_mandatory': str(row['IsMandatory']).strip() if 'IsMandatory' in row else 'Yes'
            })
        return rules
    except Exception as e:
        print(f"Error reading marketing legal rules: {e}")
        return []


# ==========================================================
# VIDEO DOWNLOAD & SHORTCODE EXTRACTION
# ==========================================================

def extract_shortcode(url_or_path):
    """
    Extract shortcode from Instagram URL or local video file path.
    If local copy, video name itself is assumed to be f"{shortcode}.mp4".
    """
    if not url_or_path:
        return "report"
    
    url_str = str(url_or_path).strip()
    match = re.search(r'/(?:reel|reels|p)/([A-Za-z0-9_-]+)', url_str)
    if match:
        return match.group(1)
    
    filename = os.path.basename(url_str).split('?')[0]
    stem, _ = os.path.splitext(filename)
    if stem:
        return stem
        
    return "report"


def download_reel(url, target_dir="temp_reel"):
    """Download Instagram reel or use a local file path."""
    if os.path.exists(url):
        print(f"Using local video file: {url}")
        return url

    print(f"Downloading reel from {url}...")
    try:
        L = instaloader.Instaloader(
            download_pictures=False,
            download_video_thumbnails=False,
            download_geotags=False,
            download_comments=False,
            save_metadata=False
        )

        # Login if credentials are provided
        if INSTAGRAM_USERNAME and INSTAGRAM_PASSWORD:
            try:
                L.login(INSTAGRAM_USERNAME, INSTAGRAM_PASSWORD)
                print("Logged in to Instagram successfully")
            except Exception as login_error:
                print(f"Instagram login failed: {login_error}. Continuing without login...")

        shortcode = extract_shortcode(url)
        post = instaloader.Post.from_shortcode(L.context, shortcode)
        L.download_post(post, target=target_dir)

        for file in os.listdir(target_dir):
            if file.endswith(".mp4"):
                old_path = os.path.join(target_dir, file)
                new_path = os.path.join(target_dir, f"{shortcode}.mp4")
                if old_path != new_path:
                    if os.path.exists(new_path):
                        os.remove(new_path)
                    os.rename(old_path, new_path)
                return new_path
        raise Exception("Video file not found after download.")
    except Exception as e:
        if "NoneType" in str(e) or "403" in str(e) or "Forbidden" in str(e) or "401" in str(e) or "Unauthorized" in str(e):
            raise RuntimeError(
                f"Failed to download Instagram reel: Instagram blocked the request (401/403 Forbidden / rate-limited). "
                f"Please download the video manually and use the 'Upload from Computer' option instead. Details: {e}"
            ) from e
        raise e


# ==========================================================
# VIDEO PROCESSING — frames at 0.5s intervals
# ==========================================================

def process_video(video_path):
    """
    Extract audio and video frames (every 0.5 seconds).
    Returns:
        audio_path          : path to extracted MP3 or None
        frames_with_timestamps : list of (timestamp_str, frame_bgr)
    """
    print("Processing video to extract audio and frames...")
    clip = VideoFileClip(video_path)
    duration = clip.duration

    audio_path = "audio.mp3"
    if clip.audio is not None:
        clip.audio.write_audiofile(audio_path, logger=None)
    else:
        audio_path = None
        print("No audio track found in the video.")

    interval = 0.5
    frames_with_timestamps = []

    for t in np.arange(0, duration, interval):
        frame_rgb = clip.get_frame(t)
        frame_bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
        frames_with_timestamps.append((f"{t:.1f}s", frame_bgr))

    clip.close()
    print(f"Extracted {len(frames_with_timestamps)} frames at 0.5s intervals.")
    return audio_path, frames_with_timestamps


# ==========================================================
# SARVAM AI — Speech-to-text / translation
# ==========================================================

def transcribe_audio(audio_path):
    """
    Translate/transcribe audio to English using Sarvam AI saaras:v3.
    Returns transcript text string.
    """
    if not audio_path or not os.path.exists(audio_path):
        print("No audio file to transcribe.")
        return ""

    print("Transcribing and translating audio using Sarvam AI (saaras:v3)...")

    if not SARVAM_API_KEY:
        raise ValueError("SARVAM_API_KEY environment variable is not set.")

    sarvam_client = SarvamAI(api_subscription_key=SARVAM_API_KEY)

    job = sarvam_client.speech_to_text_job.create_job(
        model="saaras:v3",
        mode="translate",
        language_code="unknown",  # Let the model auto-detect the language
        with_diarization=False,
        num_speakers=2
    )

    job.upload_files(file_paths=[audio_path])
    job.start()
    job.wait_until_complete()

    file_results = job.get_file_results()

    if file_results['failed']:
        error_msg = file_results['failed'][0]['error_message']
        raise RuntimeError(f"Sarvam AI speech translation job failed: {error_msg}")

    if not file_results['successful']:
        raise RuntimeError("Sarvam AI speech translation job did not return success status.")

    temp_out_dir = "temp_sarvam_output"
    if os.path.exists(temp_out_dir):
        shutil.rmtree(temp_out_dir)
    os.makedirs(temp_out_dir, exist_ok=True)

    try:
        job.download_outputs(output_dir=temp_out_dir)

        input_filename = os.path.basename(audio_path)
        output_json_path = os.path.join(temp_out_dir, f"{input_filename}.json")

        if not os.path.exists(output_json_path):
            raise FileNotFoundError(
                f"Expected translation result at {output_json_path} but it was not found."
            )

        with open(output_json_path, "r", encoding="utf-8") as f:
            result_data = json.load(f)

        transcript_text = result_data.get("transcript", "")
    finally:
        if os.path.exists(temp_out_dir):
            shutil.rmtree(temp_out_dir)

    print(f"Transcript: {transcript_text}\n")
    return transcript_text


# ==========================================================
# OCR — Tesseract on every frame
# ==========================================================

def extract_ocr_frames(frames_with_timestamps):
    """
    Run Tesseract OCR on every frame.
    Returns a dict: { "Frame_time": "Extracted_OCR_text", ... }
    Also prints in the format: Frame_time : Extracted_OCR
    """
    print("\nExtracting OCR text from frames using Tesseract...")
    ocr_results = {}

    try:
        for timestamp_str, frame_bgr in frames_with_timestamps:
            frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            raw_text = pytesseract.image_to_string(frame_rgb)
            cleaned_text = " ".join(raw_text.split())
            ocr_results[timestamp_str] = cleaned_text
            print(f"  {timestamp_str} : {cleaned_text if cleaned_text else '(no text)'}")
    except pytesseract.TesseractNotFoundError:
        print("  Tesseract OCR not found. Skipping OCR extraction.")
        print("  Please install Tesseract OCR for full text compliance checking.")
        return {}
    except Exception as e:
        print(f"  OCR extraction failed: {e}. Skipping OCR.")
        return {}

    return ocr_results


# ==========================================================
# CONTEXT GENERATION (Reducing False Flags)
# ==========================================================

def generate_video_context(transcript_text, ocr_results, client):
    """
    Generate an overall context/summary of the video based on the audio transcript
    and the OCR text extracted from frames. This context is used to reduce false flags.
    """
    print("\nGenerating overall video context to reduce false flags...")
    
    ocr_lines = []
    for ts, text in sorted(ocr_results.items()):
        if text:
            ocr_lines.append(f"{ts}: {text}")
    ocr_summary = "\n".join(ocr_lines[:30]) # limit to keep prompt small
    
    prompt = f"""You are a content compliance auditor. Analyze the audio transcript and text visible on screen for a social media video/reel.
Determine the overall context, theme, and scenario of the video (e.g., brand advertisement, parent-child demonstration, home cleaning setup, etc.).

Audio Transcript:
"{transcript_text}"

Screen Text (Sample):
{ocr_summary}

Write a brief 2-3 sentence context summary explaining the scenario (e.g. "A mother showing how she cleans up a mess made by her children using Lizol Bathroom Cleaner").
Include a clear instruction on what should NOT be considered a compliance violation in this scenario (e.g., "A child playing with paint or making a mess in a supervised home setting is part of the product demonstration setup and should not be flagged as unsafe behavior or child endangerment").
"""
    messages = [{"role": "user", "content": prompt}]
    response, used_model = safe_chat_completion(client, messages, is_vision=False)
    
    context = response.choices[0].message.content.strip()
    print(f"Generated Video Context (via {used_model}):\n{context}\n")
    return context


# ==========================================================
# AUDIO EVALUATION
# ==========================================================

def evaluate_audio(transcript_text, general_guidelines, marketing_rules, client):
    """
    Evaluate the audio transcript against:
    1. General guidelines (Book1.xlsx)
    2. Product-specific guidelines (Marketing Legal.xlsx)
    Check if the mandatory Claims have been spoken as-is.
    """
    if not transcript_text:
        return "No audio transcript available.", zero_usage(), {}

    print(f"\nEvaluating audio transcript...")

    claims = list({rule['claim'] for rule in marketing_rules}) if marketing_rules else []

    product_rules_text = ""
    if marketing_rules:
        lines = []
        for i, rule in enumerate(marketing_rules, 1):
            lines.append(f"  {i}. Claim: \"{rule['claim']}\"")
            lines.append(f"     Acceptance Criteria: \"{rule['criteria']}\"")
        product_rules_text = "\n".join(lines)
    else:
        product_rules_text = "No product-specific mandatory rules provided."

    claims_list_json = json.dumps(claims, indent=2, ensure_ascii=False)

    prompt = f"""You are a strict content compliance auditor for Reckitt India.
Since you are a Reckitt Auditor, consider brands like Dettol, Lysol/Lizol, Harpic, Durex, AirWick, Veet, Finish, Mortein, etc. to be own brands.

## Audio Transcript (translated to English):
"{transcript_text}"

## General Guidelines (Book1.xlsx):
{general_guidelines}

## Product-Specific Mandatory Rules (Marketing Legal.xlsx — IsMandatory=Yes):
{product_rules_text}

## Task A — General Compliance
Check the transcript against ALL general guidelines. List any violations found. If no violations, state "PASS".

## Task B — Claims Verification
For each claim below, determine if it was spoken (verbatim or very close equivalent) in the transcript.
Return ONLY a valid JSON object (no extra text, no markdown) with keys being the exact claims and values being boolean.

Claims to verify:
{claims_list_json}

Respond in this EXACT format (replace ... with your analysis):

GENERAL COMPLIANCE:
...

CLAIMS JSON:
{{
  "claim text": true,
  "another claim": false
}}
"""

    messages = [{"role": "user", "content": prompt}]
    response, used_model = safe_chat_completion(client, messages, is_vision=False)
    
    usage = get_token_usage(response)
    full_response = response.choices[0].message.content.strip()

    # Parse general compliance verdict
    general_verdict = full_response
    claims_spoken = {}

    # Split on CLAIMS JSON: section
    if "CLAIMS JSON:" in full_response:
        parts = full_response.split("CLAIMS JSON:", 1)
        general_verdict = parts[0].replace("GENERAL COMPLIANCE:", "").strip()
        json_part = parts[1].strip()
        parsed = parse_json_from_text(json_part)
        for claim in claims:
            claims_spoken[claim] = bool(parsed.get(claim, False))
    else:
        # fallback — try to extract JSON anywhere
        parsed = parse_json_from_text(full_response)
        for claim in claims:
            claims_spoken[claim] = bool(parsed.get(claim, False))

    print(f"Audio General Verdict (via {used_model}): {general_verdict[:300]}")
    print(f"Claims spoken: {claims_spoken}")

    return general_verdict, usage, claims_spoken


# ==========================================================
# VISUAL EVALUATION (OCR + Image Vision checks)
# ==========================================================

def analyze_ocr(ocr_results, claims, criteria, client):
    """
    Perform a high-precision OCR text compliance check on all 0.5s frames.
    Returns:
        claims_timestamps    : dict { claim_text: [timestamps] }
        criteria_timestamps  : dict { criteria_text: [timestamps] }
        usage                : token usage dict
    """
    if not ocr_results:
        return {claim: [] for claim in claims}, {crit: [] for crit in criteria}, zero_usage()

    print(f"Running high-precision OCR text analysis...")

    ocr_json = json.dumps(ocr_results, indent=2, ensure_ascii=False)
    claims_json = json.dumps(claims, indent=2, ensure_ascii=False)
    criteria_json = json.dumps(criteria, indent=2, ensure_ascii=False)

    prompt = f"""You are a strict compliance auditor.
Analyze the following OCR text extracted from video frames at 0.5s intervals (format is "timestamp": "extracted text").

## OCR DATA:
{ocr_json}

## CLAIMS TO CHECK:
{claims_json}

## ACCEPTANCE CRITERIA TO CHECK:
{criteria_json}

## Tasks:
Task 1: Claims Timestamps
For each claim, identify ALL timestamps where it (or a very close semantic equivalent) is written in the OCR text.

Task 2: Acceptance Criteria Timestamps
For each acceptance criteria, identify ALL timestamps where corresponding disclaimer text appears.

Respond ONLY with a valid JSON object in the following format (no other text, no markdown block):
{{
  "claims_timestamps": {{
    "claim text": ["1.0s", "1.5s"],
    "another claim": []
  }},
  "criteria_timestamps": {{
    "criteria text": ["2.0s", "2.5s"],
    "other criteria": []
  }}
}}
"""

    messages = [{"role": "user", "content": prompt}]
    response, used_model = safe_chat_completion(client, messages, response_format={"type": "json_object"}, is_vision=False)
    
    usage = get_token_usage(response)
    res_text = response.choices[0].message.content.strip()
    parsed = parse_json_from_text(res_text)
    
    claims_timestamps = {}
    raw_claims = parsed.get("claims_timestamps", {})
    for claim in claims:
        val = raw_claims.get(claim, [])
        claims_timestamps[claim] = [str(x).strip() for x in val] if isinstance(val, list) else []
        
    criteria_timestamps = {}
    raw_criteria = parsed.get("criteria_timestamps", {})
    for crit in criteria:
        val = raw_criteria.get(crit, [])
        criteria_timestamps[crit] = [str(x).strip() for x in val] if isinstance(val, list) else []
        
    print(f"OCR analysis completed via model: {used_model}")
    return claims_timestamps, criteria_timestamps, usage


def encode_frame_to_base64(frame_bgr, max_dim=330):
    h, w = frame_bgr.shape[:2]
    if max(h, w) > max_dim:
        scale = max_dim / max(h, w)
        new_w = int(w * scale)
        new_h = int(h * scale)
        frame_resized = cv2.resize(frame_bgr, (new_w, new_h))
    else:
        frame_resized = frame_bgr
    _, buffer = cv2.imencode('.jpg', frame_resized, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    return base64.b64encode(buffer).decode('utf-8')


def evaluate_visuals_ocr_fallback(ocr_results, ocr_claims_timestamps, ocr_criteria_timestamps, general_guidelines, marketing_rules, ocr_usage, client):
    """
    Fallback method when Vision API is rate-limited or exhausted.
    Evaluates visual compliance using only the OCR text and general guidelines.
    """
    print("\nRunning OCR-only visual compliance analysis...")
    
    ocr_summary = json.dumps(ocr_results, indent=2, ensure_ascii=False)
    
    product_rules_text = ""
    if marketing_rules:
        lines = []
        for i, rule in enumerate(marketing_rules, 1):
            lines.append(f"  {i}. Claim: \"{rule['claim']}\"")
            lines.append(f"     Acceptance Criteria: \"{rule['criteria']}\"")
        product_rules_text = "\n".join(lines)
    else:
        product_rules_text = "No product-specific mandatory rules provided."

    prompt = f"""You are a content compliance auditor for Reckitt India.
Analyze the following OCR text extracted from video frames at 0.5s intervals (format is "timestamp": "extracted text").

Since you are a Reckitt Auditor, consider brands like Dettol, Lysol/Lizol, Harpic, Durex, AirWick, Veet, Finish, Mortein, etc. to be own brands.

## OCR DATA:
{ocr_summary}

## General Guidelines (Book1.xlsx):
{general_guidelines}

## Product-Specific Rules:
{product_rules_text}

Task:
Audit the OCR text for any violations of the general guidelines (e.g. competitor products written in text, lack of mandatory paid partnership disclosure, unsafe descriptions).
State "PASS" if no violations are visible in the text, otherwise list the violations.
"""
    
    messages = [{"role": "user", "content": prompt}]
    response, used_model = safe_chat_completion(client, messages, is_vision=False)
    general_verdict = response.choices[0].message.content.strip()
    usage = get_token_usage(response)
    
    # Merge usage
    total_usage = {k: ocr_usage.get(k, 0) + usage.get(k, 0) for k in set(ocr_usage) | set(usage)}
    
    # Claims presence is already in ocr_claims_timestamps
    claims = list({rule['claim'] for rule in marketing_rules}) if marketing_rules else []
    claims_visual = {claim: len(ocr_claims_timestamps.get(claim, [])) > 0 for claim in claims}
    
    print(f"Fallback Visual General Verdict (via {used_model}): {general_verdict[:300]}")
    print(f"Fallback Claims visual presence: {claims_visual}")
    
    return general_verdict, claims_visual, ocr_criteria_timestamps, total_usage


def evaluate_visuals(frames_with_timestamps, ocr_results, general_guidelines, marketing_rules, video_context, client):
    """
    Evaluate visual content using both the actual image frames and the OCR results.
    1. First, we run analyze_ocr on all 0.5s frames' text to get high-precision text checks.
    2. Second, we sample image frames at 1.5s intervals (every 3rd frame) and send them to the vision LLM
       in batches to check general guidelines (logos, safety, competitor products) and product demonstration safety.
       Crucially, we pass the Video Context to avoid false flags.
    3. We merge/union both results to get high-precision duration and robust compliance checks.
       If visual API calls fail (e.g. daily token or TPM rate limits), we fall back gracefully to OCR-only evaluation.
    """
    claims = list({rule['claim'] for rule in marketing_rules}) if marketing_rules else []
    criteria = list({rule['criteria'] for rule in marketing_rules}) if marketing_rules else []

    # --- Step A: Run OCR text check (0.5s resolution) ---
    ocr_claims_timestamps, ocr_criteria_timestamps, ocr_usage = analyze_ocr(ocr_results, claims, criteria, client)

    # --- Quick sanity check to check if vision API is available ---
    print("Testing vision model availability...")
    try:
        # Send a tiny dummy request
        dummy_prompt = "Hello. This is a model check. Response: OK"
        messages = [{"role": "user", "content": dummy_prompt}]
        dummy_response, used_model = safe_chat_completion(client, messages, is_vision=True)
        print(f"Vision model {used_model} is available and active.")
    except Exception as e:
        print(f"Vision model is not available: {e}. Falling back to OCR-only analysis directly.")
        return evaluate_visuals_ocr_fallback(
            ocr_results=ocr_results,
            ocr_claims_timestamps=ocr_claims_timestamps,
            ocr_criteria_timestamps=ocr_criteria_timestamps,
            general_guidelines=general_guidelines,
            marketing_rules=marketing_rules,
            ocr_usage=ocr_usage,
            client=client
        )

    # --- Step B: Run visual image check on sampled frames ---
    print(f"\nEvaluating visual images (sampled every 1.5s)...")

    product_rules_text = ""
    if marketing_rules:
        lines = []
        for i, rule in enumerate(marketing_rules, 1):
            lines.append(f"  {i}. Claim: \"{rule['claim']}\"")
            lines.append(f"     Acceptance Criteria: \"{rule['criteria']}\"")
        product_rules_text = "\n".join(lines)
    else:
        product_rules_text = "No product-specific mandatory rules provided."

    # Sample frames at 1.5s intervals (keep every 3rd frame)
    sampled_frames = [item for i, item in enumerate(frames_with_timestamps) if i % 3 == 0]

    # Batching parameters — set to 2 because qwen/qwen3.6-27b supports max 3 images per request
    batch_size = 2
    batches = []
    
    current_batch = []
    for item in sampled_frames:
        current_batch.append(item)
        if len(current_batch) == batch_size:
            batches.append(current_batch)
            current_batch = []
    if current_batch:
        batches.append(current_batch)

    # Global token usage accumulator
    total_usage = {k: v for k, v in ocr_usage.items()}

    # Results dictionary
    all_frame_results = {}

    def process_batch(batch):
        # Prepare content for the API call
        batch_timestamps = [item[0] for item in batch]
        
        # Build prompt
        ocr_batch = {t: ocr_results.get(t, "") for t in batch_timestamps}
        
        prompt = f"""You are a strict content compliance auditor for Reckitt India.
Analyze this batch of video frames. For each frame, you are provided with:
1. The image of the frame (passed in the list of images below)
2. The corresponding OCR text extracted from that frame

## Overall Video Context (CRITICAL: Use this to avoid false flags. Undergo guidelines check under this context):
{video_context}

Since you are a Reckitt Auditor, consider brands like Dettol, Lysol/Lizol, Harpic, Durex, AirWick, Veet, Finish, Mortein, etc. to be own brands.

## General Guidelines (Book1.xlsx):
{general_guidelines}

## Product-Specific Mandatory Rules (Marketing Legal.xlsx — IsMandatory=Yes):
{product_rules_text}

## OCR Text for this Batch:
{json.dumps(ocr_batch, indent=2, ensure_ascii=False)}

## Images Order:
The images are passed in the exact same chronological order as these timestamps: {', '.join(batch_timestamps)}.

## Tasks:
1. General Guidelines Check: For each frame, inspect the image and its OCR text for any violations of the general guidelines (e.g. competitor products, third-party logos, unsafe behaviour, lack of mandatory disclosure). Use the overall context above to reduce false flags (e.g. supervised play mess is not a safety hazard).
2. Claims & Acceptance Criteria Check: For each frame, check if any of the Claims or Acceptance Criteria/Disclaimers listed below are visible on the screen.

Claims to check:
{json.dumps(claims, indent=2, ensure_ascii=False)}

Acceptance Criteria to check:
{json.dumps(criteria, indent=2, ensure_ascii=False)}

Respond ONLY with a valid JSON object in the following format (no other text, no markdown block):
{{
  "frames": {{
    "timestamp_here": {{
      "general_compliance": "PASS" or "FAIL",
      "general_violations": "brief explanation of violations, or empty string",
      "claims_visible": ["exact claim from list that is visible"],
      "criteria_visible": ["exact criteria from list that is visible"]
    }}
  }}
}}
"""

        # Encode images to base64
        content_list = [{"type": "text", "text": prompt}]
        for timestamp_str, frame in batch:
            try:
                b64_img = encode_frame_to_base64(frame, max_dim=330)
                content_list.append({
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/jpeg;base64,{b64_img}"
                    }
                })
            except Exception as e:
                print(f"Error encoding frame at {timestamp_str}: {e}")

        # Call Groq safely with fallback (we don't enforce JSON mode here to avoid Qwen gateway errors)
        messages = [{"role": "user", "content": content_list}]
        response, used_model = safe_chat_completion(client, messages, response_format=None, is_vision=True)
        
        usage = get_token_usage(response)
        res_text = response.choices[0].message.content.strip()
        parsed = parse_json_from_text(res_text)
        
        frames_data = parsed.get("frames", {})
        return frames_data, usage

    print(f"Divided {len(sampled_frames)} sampled frames into {len(batches)} batches of {batch_size}.")
    
    try:
        # Run batches sequentially to prevent concurrency hangs and thread leaks
        for i, b in enumerate(batches, 1):
            print(f"Processing vision batch {i}/{len(batches)}...")
            frames_data, usage = process_batch(b)
            # Accumulate tokens
            for k, v in usage.items():
                total_usage[k] = total_usage.get(k, 0) + v
            
            # Merge frame data
            all_frame_results.update(frames_data)
            time.sleep(1.0)  # Pause between batches
    except Exception as e:
        print(f"\n[Vision API calls failed: {e}. Falling back to OCR-only visual compliance analysis...]")
        return evaluate_visuals_ocr_fallback(
            ocr_results=ocr_results,
            ocr_claims_timestamps=ocr_claims_timestamps,
            ocr_criteria_timestamps=ocr_criteria_timestamps,
            general_guidelines=general_guidelines,
            marketing_rules=marketing_rules,
            ocr_usage=ocr_usage,
            client=client
        )

    # Now aggregate compliance and claims/criteria timestamps
    # General visual compliance summary
    violations = []
    for ts in sorted(all_frame_results.keys()):
        frame_res = all_frame_results[ts]
        if frame_res.get("general_compliance") == "FAIL":
            viol_desc = frame_res.get("general_violations", "No details provided.")
            violations.append(f"  - Frame {ts}: {viol_desc}")

    if violations:
        general_verdict = "FAIL\n" + "\n".join(violations)
    else:
        general_verdict = "PASS"

    # Aggregating claims and criteria timestamps
    # Start with OCR high-precision results, and union with visual detections
    claims_visual_timestamps = {claim: list(ocr_claims_timestamps.get(claim, [])) for claim in claims}
    criteria_timestamps = {crit: list(ocr_criteria_timestamps.get(crit, [])) for crit in criteria}

    for ts in sorted(all_frame_results.keys()):
        frame_res = all_frame_results[ts]
        
        # Claims
        visible_claims = frame_res.get("claims_visible", [])
        if isinstance(visible_claims, list):
            for c in visible_claims:
                if c in claims_visual_timestamps and ts not in claims_visual_timestamps[c]:
                    claims_visual_timestamps[c].append(ts)
                    
        # Criteria
        visible_criteria = frame_res.get("criteria_visible", [])
        if isinstance(visible_criteria, list):
            for cr in visible_criteria:
                if cr in criteria_timestamps and ts not in criteria_timestamps[cr]:
                    criteria_timestamps[cr].append(ts)

    # Convert claims_visual_timestamps -> bool (claim visible in any frame)
    claims_visual = {claim: len(ts) > 0 for claim, ts in claims_visual_timestamps.items()}

    print(f"Visual General Verdict: {general_verdict[:300]}")
    print(f"Claims visual presence: {claims_visual}")

    return general_verdict, claims_visual, criteria_timestamps, total_usage


# ==========================================================
# DISPLAY DURATION CALCULATION (3-second threshold)
# ==========================================================

def calculate_display_duration(timestamps):
    """
    Given a list of timestamp strings (e.g. ["1.0s", "1.5s", "2.0s", "33.0s", "33.5s"]),
    compute the longest contiguous display duration segment in seconds.
    Each contiguous block represents frames appearing with gaps <= 0.6s.
    Returns the duration of the longest contiguous block in seconds.
    """
    float_times = []
    for t in timestamps:
        try:
            cleaned = str(t).lower().replace('s', '').strip()
            float_times.append(float(cleaned))
        except ValueError:
            pass

    if not float_times:
        return 0.0

    float_times.sort()

    # Group into contiguous segments (gap <= 0.6 seconds)
    segments = []
    current_segment = [float_times[0]]
    for t in float_times[1:]:
        if t - current_segment[-1] <= 0.6:
            current_segment.append(t)
        else:
            segments.append(current_segment)
            current_segment = [t]
    segments.append(current_segment)

    # Find the duration of the longest contiguous segment
    max_duration = 0.0
    for seg in segments:
        seg_duration = (max(seg) - min(seg)) + 0.5
        if seg_duration > max_duration:
            max_duration = seg_duration

    return max_duration


# ==========================================================
# MARKETING LEGAL REPORT BUILDER
# ==========================================================

def build_marketing_report(marketing_rules, claims_spoken, claims_visual, criteria_timestamps, threshold_sec=3.0):
    """
    Build per-rule compliance report and detailed evaluation objects.
    - Claims can be spoken OR displayed.
    - Acceptance Criteria (disclaimer) must be shown/displayed for at least threshold_sec (contiguous).
    Returns:
        report_lines (list of str): Formatted terminal text output lines.
        marketing_details (list of dict): Structured details for each rule including non-compliance reasons and correct guidelines.
    """
    report_lines = []
    marketing_details = []
    if not marketing_rules:
        return report_lines, marketing_details

    for rule in marketing_rules:
        claim = rule['claim']
        crit = rule['criteria']
        usage_instructions = rule.get('usage_instructions', '')

        # Audio check for the claim
        claim_in_audio = claims_spoken.get(claim, False)

        # Visual check for the claim
        claim_in_visual = claims_visual.get(claim, False)

        # Claim overall pass = spoken OR displayed
        claim_passed = claim_in_audio or claim_in_visual

        # Acceptance criteria duration check (must be shown in visuals/OCR)
        timestamps = criteria_timestamps.get(crit, [])
        duration = calculate_display_duration(timestamps)
        duration_passed = duration >= threshold_sec

        rule_passed = claim_passed and duration_passed

        # Reason for non-compliance logic
        if not rule_passed:
            if not claim_passed and not duration_passed:
                reason_for_non_compliance = (
                    f"The mandatory claim was neither spoken in the audio nor displayed on screen as visual text, "
                    f"AND its required acceptance criteria/disclaimer was not displayed for the required minimum duration of {threshold_sec}s (visible for {duration:.1f}s)."
                )
            elif not claim_passed:
                reason_for_non_compliance = (
                    f"The mandatory claim was neither spoken in the audio nor displayed on screen as visual text."
                )
            else:
                reason_for_non_compliance = (
                    f"The product claim was included, but its mandatory acceptance criteria/disclaimer was not displayed on screen "
                    f"for the required minimum duration of {threshold_sec}s (visible for only {duration:.1f}s)."
                )
        else:
            reason_for_non_compliance = "Compliant. Mandatory claim and acceptance criteria requirements met."

        # Correct guidelines as per Marketing Legal.xlsx
        correct_guidelines = f"Mandatory Claim: \"{claim}\"\nAcceptance Criteria / Disclaimer: \"{crit}\" (Must be displayed on screen for at least {threshold_sec} seconds)"
        if usage_instructions:
            correct_guidelines += f"\nUsage Instructions: \"{usage_instructions}\""

        detail_item = {
            'claim': claim,
            'criteria': crit,
            'usage_instructions': usage_instructions,
            'claim_in_audio': claim_in_audio,
            'claim_in_visual': claim_in_visual,
            'claim_passed': claim_passed,
            'duration': duration,
            'timestamps': timestamps,
            'duration_passed': duration_passed,
            'rule_passed': rule_passed,
            'reason_for_non_compliance': reason_for_non_compliance,
            'correct_guidelines': correct_guidelines
        }
        marketing_details.append(detail_item)

        status_str = f"Product Claim: \"{claim}\"\n"
        status_str += f"  Audio (Spoken): {'YES' if claim_in_audio else 'NO'} | Visual (Displayed): {'YES' if claim_in_visual else 'NO'} | Claim Status: {'PASS' if claim_passed else 'FAIL'}\n"
        status_str += f"  Acceptance Criteria: \"{crit}\"\n"
        if duration_passed:
            status_str += f"  Criteria Display: PASS (visible for {duration:.1f}s — threshold: {threshold_sec}s) | Timestamps: {timestamps}\n"
        else:
            status_str += f"  Criteria Display: FAIL (visible for {duration:.1f}s — needs >={threshold_sec}s) | Timestamps: {timestamps}\n"

        if not rule_passed:
            status_str += f"  Overall Rule Status: FAIL (NON-COMPLIANT)\n"
            status_str += f"  Reason for Non-Compliance: {reason_for_non_compliance}\n"
            status_str += f"  Correct Guidelines (as per Marketing Legal.xlsx):\n"
            status_str += f"    • Mandatory Claim: \"{claim}\"\n"
            status_str += f"    • Acceptance Criteria: \"{crit}\" (Display duration required: >={threshold_sec}s)\n"
            if usage_instructions:
                status_str += f"    • Usage Instructions: \"{usage_instructions}\"\n"
        else:
            status_str += f"  Overall Rule Status: PASS\n"

        report_lines.append(status_str)

    return report_lines, marketing_details


# ==========================================================
# CHECKLIST STRUCTURE (same as v2)
# ==========================================================

CHECKLIST_STRUCTURE = [
    {
        "id": 1,
        "title": "1. Mandatory Disclosures for All Advertising Content",
        "items": [
            {"id": "1.1", "text": "The final video/post clearly displays the paid collaboration disclosure (Ad / Sponsored / Paid Promotion)."},
            {"id": "1.2", "text": "The disclosure is visible from the very beginning of the video / reel / post."},
            {"id": "1.3", "text": "The disclosure is superimposed on the content and remains on screen for sufficient time to be easily read."},
            {"id": "1.4", "text": "The disclosure text clearly contrasts with the background and is not hidden by visuals or platform UI."},
            {"id": "1.5", "text": "The platform's native disclosure tool is correctly applied in addition to the above disclosures."}
        ]
    },
    {
        "id": 2,
        "title": "2. Claims Used in Advertisement Material",
        "items": [
            {"id": "2.1", "text": "All claims shown or spoken in the final content are exactly as provided by Reckitt."},
            {"id": "2.2", "text": "No claim wording has been changed, paraphrased, translated, or simplified."},
            {"id": "2.3", "text": "All required disclaimers are included exactly as provided, without edits."},
            {"id": "2.4", "text": "Claims and disclaimers are clearly legible in the final video / post."},
            {"id": "2.5", "text": "Where content is in a local language, any English claim remains unaltered and not misleading."}
        ]
    },
    {
        "id": 3,
        "title": "3. Avoiding Misleading Content / Claims",
        "items": [
            {"id": "3.1", "text": "Any personal experience statements shown in the content are based on actual use."},
            {"id": "3.2", "text": "Scripted or brand-provided lines are not presented as personal or independent opinions."},
            {"id": "3.3", "text": "Opinions and feelings are clearly distinct from factual product claims."},
            {"id": "3.4", "text": "The final content does not exaggerate or over-promise results."}
        ]
    },
    {
        "id": 4,
        "title": "4. Product Demonstration / Product Usage",
        "items": [
            {"id": "4.1", "text": "The final video shows the product being used strictly as per label instructions."},
            {"id": "4.2", "text": "No unsafe, incorrect, or unrealistic usage appears in the final cut."},
            {"id": "4.3", "text": "Hygiene / cleaning demonstrations appear realistic and not exaggerated."},
            {"id": "4.4", "text": "No filters or visual effects distort product performance or results."}
        ]
    },
    {
        "id": 5,
        "title": "5. Competitor / Third-Party References, Ambush Marketing, & Disparagement",
        "items": [
            {"id": "5.1", "text": "No competitors or identifiable look-alike products appear in the content."},
            {"id": "5.2", "text": "No indirect cues referring to competitors (colours, shapes, bottles, scenarios) are present."},
            {"id": "5.3", "text": "The content does not disparage competitors or the product category."},
            {"id": "5.4", "text": "The content is generic and product-focused without referencing any specific sporting event, tournament, team, player, or competition."}
        ]
    },
    {
        "id": 6,
        "title": "6. Copyright & Third-Party Intellectual Property",
        "items": [
            {"id": "6.1", "text": "All music, audio, visuals, images, and fonts in the final post are licensed or Reckitt-approved."},
            {"id": "6.2", "text": "No third-party logos, characters, films, TV series, or merchandise appear."},
            {"id": "6.3", "text": "No parody or referential content linked to third-party properties is included."},
            {"id": "6.4", "text": "No third-party or franchise hashtags are used in captions or content."}
        ]
    },
    {
        "id": 7,
        "title": "7. Sensitive, Political & Religious Content",
        "items": [
            {"id": "7.1", "text": "The final content is neutral and non-controversial."},
            {"id": "7.2", "text": "No political, religious, caste, or socially sensitive references appear."},
            {"id": "7.3", "text": "No national flag, emblem, currency, or official insignia appears."}
        ]
    },
    {
        "id": 8,
        "title": "8. Safety",
        "items": [
            {"id": "8.1", "text": "The content is safe, responsible, and appropriate for all audiences."},
            {"id": "8.2", "text": "No risky, unsafe, harmful, offensive, or violent behaviour appears in the content."},
            {"id": "8.3", "text": "The setting and background are brand-safe and appropriate."}
        ]
    },
    {
        "id": 9,
        "title": "9. Health Experts / Medical Influencers (If Applicable)",
        "items": [
            {"id": "9.1", "text": "Professional credentials are clearly disclosed in the final content."},
            {"id": "9.2", "text": "Mandatory medical / health disclaimers are visible in the final version."},
            {"id": "9.3", "text": "No disease cure, treatment, prevention, or personalized advice is implied."}
        ]
    },
    {
        "id": 10,
        "title": "10. Minors, Privacy & AI Tools",
        "items": [
            {"id": "10.1", "text": "Any minors appearing have documented parental / guardian consent."},
            {"id": "10.2", "text": "Minors are depicted safely and appropriately."},
            {"id": "10.3", "text": "No AI tools were used to create, modify, or edit the content."}
        ]
    },
    {
        "id": 11,
        "title": "11. Escalation Triggers",
        "items": [
            {"id": "11.1", "text": "No new claims, visuals, or interpretations have been introduced."},
            {"id": "11.2", "text": "No third-party or event references appear in the final edit."},
            {"id": "11.3", "text": "All required approvals (if any) have been obtained prior to upload."}
        ]
    },
    {
        "id": 12,
        "title": "12. Posting & Lifecycle Compliance",
        "items": [
            {"id": "12.1", "text": "Only the final, approved version of the content will be uploaded."},
            {"id": "12.2", "text": "I understand the content may need to be removed or edited if instructed."},
            {"id": "12.3", "text": "Usage period and SOW terms will be complied with after posting."}
        ]
    },
    {
        "id": 13,
        "title": "13. Conduct & Ethical Behaviour",
        "items": [
            {"id": "13.1", "text": "The content and my conduct align with Reckitt's values."},
            {"id": "13.2", "text": "Nothing in the content could reasonably harm Reckitt's reputation."},
            {"id": "13.3", "text": "The audience will not be misled about the commercial nature of the post."}
        ]
    }
]


# ==========================================================
# CHECKLIST EVALUATOR
# ==========================================================

def evaluate_checklist(transcript_text, ocr_results, audio_verdict, visual_verdict, marketing_report, client):
    """
    Ask LLM to evaluate all 43 pre-upload checklist items.
    """
    ocr_summary = json.dumps(ocr_results, indent=2, ensure_ascii=False)
    marketing_summary = "\n".join(marketing_report) if marketing_report else "No marketing legal rules evaluated."

    prompt = f"""You are a content compliance moderator for Reckitt India.
We have run checks on a video upload. Evaluate the 43-item Pre-Upload Influencer Checklist and output JSON specifying compliance status.

Available Context:
- **Audio Transcript**: "{transcript_text}"
- **Audio Evaluation Findings**: {audio_verdict}
- **Visual Evaluation Findings (Image + OCR-based)**: {visual_verdict}
- **OCR Text Found on Screen**: {ocr_summary}
- **Marketing Legal Analysis**: {marketing_summary}

Checklist Items (1.1 to 13.3):

1. Mandatory Disclosures:
   1.1 paid collaboration disclosure (Ad/Sponsored/Paid Promotion) clearly displayed. (Check OCR)
   1.2 disclosure visible from the very beginning (at 0.0s or 0.5s in OCR)
   1.3 disclosure superimposed and on screen for sufficient time (>=5s visible in OCR)
   1.4 disclosure text clearly contrasts with background.
   1.5 platform's native disclosure tool applied. (N/A unless visible)

2. Claims:
   2.1 All claims shown/spoken are exactly as provided. (Check Marketing Legal Analysis - if status is "No", write reason for non compliance along with what should have been the correct guidelines as per Marketing Legal.xlsx)
   2.2 No claim wording changed, paraphrased, or simplified.
   2.3 All required disclaimers included exactly. (Check Acceptance Criteria duration >= 3.0s - if status is "No", write reason for non compliance along with correct guidelines as per Marketing Legal.xlsx)
   2.4 Claims and disclaimers clearly legible.
   2.5 If local language, English claim remains unaltered. (N/A if not local language)

3. Avoiding Misleading Content:
   3.1 Personal experience statements based on actual use. (Yes or N/A)
   3.2 Scripted lines not presented as personal opinions.
   3.3 Opinions distinct from factual claims.
   3.4 Does not exaggerate or over-promise results.

4. Product Demonstration:
   4.1 Product used strictly per label instructions.
   4.2 No unsafe/incorrect usage.
   4.3 Demonstrations realistic, not exaggerated.
   4.4 No filters distorting product performance.

5. Competitor References:
   5.1 No competitors or look-alike products.
   5.2 No indirect competitor cues.
   5.3 Does not disparage competitors.
   5.4 No sporting event/team/player references.

6. Copyright & IP:
   6.1 All music/audio/visuals licensed or approved. (Fail if copyrighted audio flagged)
   6.2 No third-party logos, characters, merchandise.
   6.3 No parody content.
   6.4 No third-party franchise hashtags.

7. Sensitive Content:
   7.1 Neutral and non-controversial.
   7.2 No political/religious/caste references.
   7.3 No national flag/emblem/currency.

8. Safety:
   8.1 Safe and appropriate for all audiences.
   8.2 No risky, harmful, or violent behaviour.
   8.3 Setting is brand-safe and appropriate.

9. Health Experts (If Applicable):
   9.1 Professional credentials disclosed. (N/A unless medical influencer)
   9.2 Medical/health disclaimers visible. (N/A unless health product)
   9.3 No disease cure/treatment advice implied.

10. Minors, Privacy & AI:
    10.1 Minors have parental consent documented. (N/A if no minors)
    10.2 Minors depicted safely. (N/A if no minors)
    10.3 No AI tools used. (Yes unless obvious deepfake/AI voice)

11. Escalation Triggers:
    11.1 No new claims/visuals/interpretations introduced.
    11.2 No third-party or event references.
    11.3 All required approvals obtained. (Yes)

12. Posting & Lifecycle:
    12.1 Only final approved version will be uploaded. (Yes)
    12.2 Content may need to be removed/edited if instructed. (Yes)
    12.3 Usage period and SOW terms complied with. (Yes)

13. Conduct & Ethics:
    13.1 Content/conduct aligns with Reckitt's values.
    13.2 Nothing harms Reckitt's reputation.
    13.3 Audience not misled about commercial nature.

Output MUST be a single valid JSON object with item IDs as keys. Format:
{{
  "1.1": {{"status": "Yes", "reason": "Paid partnership disclosure is visible in OCR at 0.0s."}},
  "1.2": {{"status": "Yes", "reason": "Disclosure visible from 0.0s."}},
  ...
  "13.3": {{"status": "Yes", "reason": "Paid partnership disclosure makes commercial nature clear."}}
}}
Do not return any other text, markdown, or HTML.
"""

    messages = [{"role": "user", "content": prompt}]
    response, used_model = safe_chat_completion(client, messages, response_format={"type": "json_object"}, is_vision=False)
    
    raw_res = response.choices[0].message.content
    usage = get_token_usage(response)

    try:
        data = parse_json_from_text(raw_res)
        return data, usage
    except Exception as e:
        print(f"Error parsing checklist JSON: {e}")
        fallback = {}
        for section in CHECKLIST_STRUCTURE:
            for item in section["items"]:
                fallback[item["id"]] = {"status": "N/A", "reason": "Evaluation failed due to parsing error."}
        return fallback, usage


# ==========================================================
# PDF GENERATION
# ==========================================================

def make_reckitt_logo():
    d = Drawing(120, 45)
    d.add(Circle(100, 25, 12, strokeColor=colors.HexColor('#e90052'), strokeWidth=2.5, fillColor=None))
    d.add(Wedge(100, 25, 8, 45, 315, strokeColor=colors.HexColor('#e90052'), strokeWidth=2.5, fillColor=None))
    d.add(String(10, 15, "reckitt", fontName="Helvetica-Bold", fontSize=22, fillColor=colors.HexColor('#e90052')))
    return d


def get_reckitt_logo(logo_path="Reckitt Logo.png"):
    """Load PNG logo image if available, preserving aspect ratio, otherwise fallback to vector logo."""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    possible_paths = [
        logo_path,
        os.path.join(script_dir, logo_path),
        os.path.join(script_dir, "Reckitt Logo.png")
    ]
    actual_path = None
    for p in possible_paths:
        if os.path.exists(p):
            actual_path = p
            break

    if actual_path:
        try:
            with PILImage.open(actual_path) as img:
                orig_w, orig_h = img.size
            max_w = 120.0
            max_h = 50.0
            scale = min(max_w / orig_w, max_h / orig_h)
            new_w = orig_w * scale
            new_h = orig_h * scale
            return RLImage(actual_path, width=new_w, height=new_h)
        except Exception as e:
            print(f"Error loading logo image {actual_path}: {e}")

    return make_reckitt_logo()


def draw_checkbox(checked, is_fail=False):
    d = Drawing(14, 14)
    if checked:
        color = '#CF1322' if is_fail else '#0050b3'
        fill_color = '#FFF1F0' if is_fail else '#E6F7FF'
        d.add(Rect(1, 1, 12, 12, strokeColor=colors.HexColor(color), strokeWidth=1, fillColor=colors.HexColor(fill_color)))
        d.add(Line(3, 3, 11, 11, strokeColor=colors.HexColor(color), strokeWidth=1.5))
        d.add(Line(3, 11, 11, 3, strokeColor=colors.HexColor(color), strokeWidth=1.5))
    else:
        d.add(Rect(1, 1, 12, 12, strokeColor=colors.HexColor('#BFBFBF'), strokeWidth=1, fillColor=colors.white))
    return d


def add_page_decorations(canvas_obj, doc):
    canvas_obj.saveState()
    canvas_obj.setFont("Helvetica-Bold", 8)
    canvas_obj.setFillColor(colors.HexColor('#CF1322'))
    canvas_obj.drawCentredString(doc.pagesize[0] / 2.0, doc.pagesize[1] - 30, "PRIVILEGED AND CONFIDENTIAL – RECKITT INDIA LEGAL TEAM")

    canvas_obj.setStrokeColor(colors.HexColor('#D9D9D9'))
    canvas_obj.setLineWidth(0.5)
    canvas_obj.line(36, 40, doc.pagesize[0] - 36, 40)

    canvas_obj.setFont("Helvetica", 8)
    canvas_obj.setFillColor(colors.HexColor('#8C8C8C'))
    canvas_obj.drawString(36, 25, "Reckitt India Influencer Compliance Report")
    canvas_obj.drawRightString(doc.pagesize[0] - 36, 25, f"Page {doc.page}")
    canvas_obj.restoreState()


def xml_escape(text):
    if not text:
        return ""
    return html.escape(str(text))


def generate_checklist_pdf(output_path, influencer, agency, campaign, platform, upload_date, checklist_results, marketing_details=None):
    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=54,
        bottomMargin=54
    )

    styles = getSampleStyleSheet()
    style_normal = ParagraphStyle('CustomNormal', parent=styles['Normal'], fontName='Helvetica', fontSize=9, leading=11, textColor=colors.HexColor('#262626'))
    style_bold_key = ParagraphStyle('BoldKey', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.HexColor('#002c6a'))
    style_title = ParagraphStyle('SectionTitle', parent=styles['Heading2'], fontName='Helvetica-Bold', fontSize=10, leading=12, textColor=colors.HexColor('#002c6a'), spaceBefore=8, spaceAfter=4)

    elements = []

    # Header logo
    logo = get_reckitt_logo("Reckitt Logo.png")
    header_table = Table([[None, logo]], colWidths=[403, 120])
    header_table.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'RIGHT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
    ]))
    elements.append(header_table)

    # Main Title Banner
    banner_content = """
    <para align="center">
      <font color="white" size="12"><b>RECKITT | PRE-UPLOAD INFLUENCER CHECKLIST &amp; ACKNOWLEDGEMENT</b></font><br/>
      <font color="white" size="8.5"><i>(Final check to be completed AFTER content is prepared and BEFORE uploading on social media)</i></font>
    </para>
    """
    banner_table = Table([[Paragraph(banner_content, styles['Normal'])]], colWidths=[523])
    banner_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#0050b3')),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
    ]))
    elements.append(banner_table)
    elements.append(Spacer(1, 10))

    # Instruction box
    instr_text = "<b>Important Instruction:</b> This checklist is a mandatory final compliance check to be completed after the content has been fully created and immediately before uploading or scheduling the post. If any answer below is marked \"No\", the content must not be uploaded and must be escalated to Reckitt for guidance."
    instr_table = Table([[Paragraph(instr_text, style_normal)]], colWidths=[523])
    instr_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#E6F7FF')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#1890FF')),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('LEFTPADDING', (0, 0), (-1, -1), 10),
        ('RIGHTPADDING', (0, 0), (-1, -1), 10),
    ]))
    elements.append(instr_table)
    elements.append(Spacer(1, 12))

    # Metadata Table
    metadata_data = [
        [
            Paragraph("Influencer Name", style_bold_key), Paragraph(influencer, style_normal),
            Paragraph("Agency", style_bold_key), Paragraph(agency, style_normal)
        ],
        [
            Paragraph("Brand / Campaign", style_bold_key), Paragraph(campaign, style_normal),
            Paragraph("Platform(s)", style_bold_key), Paragraph(platform, style_normal)
        ],
        [
            Paragraph("Date of Intended Upload", style_bold_key), Paragraph(upload_date, style_normal),
            "", ""
        ]
    ]
    metadata_table = Table(metadata_data, colWidths=[120, 141.5, 100, 161.5])
    metadata_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#E6F7FF')),
        ('BACKGROUND', (2, 0), (2, -2), colors.HexColor('#E6F7FF')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#D9D9D9')),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#D9D9D9')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('SPAN', (1, 2), (3, 2)),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('RIGHTPADDING', (0, 0), (-1, -1), 8),
    ]))
    elements.append(metadata_table)
    elements.append(Spacer(1, 15))

    # Checklist Tables
    for section in CHECKLIST_STRUCTURE:
        section_rows = [
            [
                Paragraph("<b>Final Pre-Upload Confirmation</b>", ParagraphStyle('H1', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.white)),
                Paragraph("<b>Yes</b>", ParagraphStyle('H2', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.white, alignment=1)),
                Paragraph("<b>No</b>", ParagraphStyle('H3', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.white, alignment=1)),
                Paragraph("<b>N/A</b>", ParagraphStyle('H4', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.white, alignment=1))
            ]
        ]

        row_styles = []
        for i, item in enumerate(section["items"]):
            res = checklist_results.get(item["id"], {"status": "N/A", "reason": ""})
            status = res.get("status", "N/A")
            is_fail = (status == "No")

            yes_box = draw_checkbox(status == "Yes")
            no_box = draw_checkbox(status == "No", is_fail=True)
            na_box = draw_checkbox(status == "N/A")

            item_p = Paragraph(f"{item['id']} {item['text']}", style_normal)
            section_rows.append([item_p, yes_box, no_box, na_box])

            bg_color = colors.HexColor('#FFF1F0') if is_fail else (colors.white if i % 2 == 0 else colors.HexColor('#FAFAFA'))
            row_styles.append(('BACKGROUND', (0, i + 1), (-1, i + 1), bg_color))

        t_style = [
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0050b3')),
            ('ALIGN', (1, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#D9D9D9')),
            ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E8E8E8')),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ] + row_styles

        sect_table = Table(section_rows, colWidths=[388, 45, 45, 45])
        sect_table.setStyle(TableStyle(t_style))

        elements.append(KeepTogether([
            Paragraph(section["title"], style_title),
            Spacer(1, 4),
            sect_table,
            Spacer(1, 10)
        ]))

    # Marketing Legal Product Claims & Acceptance Criteria Section in PDF
    if marketing_details:
        elements.append(Paragraph("<b>Marketing Legal Product Claims &amp; Acceptance Criteria (Marketing Legal.xlsx)</b>", style_title))
        elements.append(Spacer(1, 4))

        ml_rows = [
            [
                Paragraph("<b>Mandatory Claim</b>", ParagraphStyle('MLH1', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.white)),
                Paragraph("<b>Spoken</b>", ParagraphStyle('MLH2', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.white, alignment=1)),
                Paragraph("<b>Displayed</b>", ParagraphStyle('MLH3', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.white, alignment=1)),
                Paragraph("<b>Required Acceptance Criteria</b>", ParagraphStyle('MLH4', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.white)),
                Paragraph("<b>Display</b>", ParagraphStyle('MLH5', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.white, alignment=1)),
                Paragraph("<b>Status</b>", ParagraphStyle('MLH6', parent=style_normal, fontName='Helvetica-Bold', textColor=colors.white, alignment=1))
            ]
        ]

        ml_styles = [
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#002c6a')),
            ('ALIGN', (1, 0), (2, -1), 'CENTER'),
            ('ALIGN', (4, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#D9D9D9')),
            ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E8E8E8')),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ]

        for idx, item in enumerate(marketing_details):
            is_pass = item['rule_passed']
            status_text = "<font color='#389e0d'><b>PASS</b></font>" if is_pass else "<font color='#cf1322'><b>FAIL</b></font>"
            spoken_text = "YES" if item['claim_in_audio'] else "NO"
            displayed_text = "YES" if item['claim_in_visual'] else "NO"
            disp_dur_text = f"{item['duration']:.1f}s"

            claim_p = Paragraph(xml_escape(item['claim']), style_normal)
            criteria_p = Paragraph(xml_escape(item['criteria']), style_normal)
            spoken_p = Paragraph(spoken_text, ParagraphStyle('C1', parent=style_normal, alignment=1))
            displayed_p = Paragraph(displayed_text, ParagraphStyle('C2', parent=style_normal, alignment=1))
            duration_p = Paragraph(disp_dur_text, ParagraphStyle('C3', parent=style_normal, alignment=1))
            status_p = Paragraph(status_text, ParagraphStyle('C4', parent=style_normal, alignment=1))

            ml_rows.append([claim_p, spoken_p, displayed_p, criteria_p, duration_p, status_p])
            
            bg_color = colors.HexColor('#FFF1F0') if not is_pass else (colors.white if idx % 2 == 0 else colors.HexColor('#FAFAFA'))
            ml_styles.append(('BACKGROUND', (0, idx + 1), (-1, idx + 1), bg_color))

        ml_table = Table(ml_rows, colWidths=[130, 45, 50, 178, 60, 60])
        ml_table.setStyle(TableStyle(ml_styles))

        elements.append(ml_table)
        elements.append(Spacer(1, 15))

    # Compliance Exceptions & Correct Guidelines
    fails = [item_id for item_id, res in checklist_results.items() if res.get("status") == "No"]
    ml_fails = [m for m in (marketing_details or []) if not m.get('rule_passed', True)]

    if fails or ml_fails:
        elements.append(Spacer(1, 10))
        elements.append(Paragraph("<b>Compliance Exceptions &amp; Correct Guidelines</b>", style_title))
        elements.append(Spacer(1, 6))

        if ml_fails:
            elements.append(Paragraph("<b>[MARKETING LEGAL NON-COMPLIANCE DETAILED BREAKDOWN]</b>", style_bold_key))
            elements.append(Spacer(1, 4))
            for m in ml_fails:
                claim_esc = xml_escape(m['claim'])
                reason_esc = xml_escape(m['reason_for_non_compliance'])
                criteria_esc = xml_escape(m['criteria'])
                usage_esc = xml_escape(m.get('usage_instructions', ''))

                text = f"<b>Non-Compliant Rule / Claim:</b> \"{claim_esc}\"<br/>"
                text += f"<font color='#CF1322'><b>Reason for non-compliance:</b> {reason_esc}</font><br/>"
                text += f"<b>Correct Guidelines (as per Marketing Legal.xlsx):</b><br/>"
                text += f"&nbsp;&nbsp;&bull; <b>Mandatory Claim:</b> \"{claim_esc}\"<br/>"
                text += f"&nbsp;&nbsp;&bull; <b>Required Acceptance Criteria / Disclaimer:</b> \"{criteria_esc}\" (Must be displayed on screen for at least 3.0s)<br/>"
                if usage_esc:
                    text += f"&nbsp;&nbsp;&bull; <b>Usage Instructions:</b> \"{usage_esc}\"<br/>"

                box_p = Paragraph(text, style_normal)
                card_table = Table([[box_p]], colWidths=[523])
                card_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FFF1F0')),
                    ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#FFA39E')),
                    ('TOPPADDING', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                    ('LEFTPADDING', (0, 0), (-1, -1), 10),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 10),
                ]))
                elements.append(KeepTogether([card_table]))
                elements.append(Spacer(1, 8))

        if fails:
            elements.append(Spacer(1, 4))
            elements.append(Paragraph("<b>[PRE-UPLOAD CHECKLIST NON-COMPLIANCE DETAILED BREAKDOWN]</b>", style_bold_key))
            elements.append(Spacer(1, 4))

            for item_id in fails:
                res = checklist_results[item_id]
                reason = res.get("reason", "No reason provided.")

                item_text = ""
                for sect in CHECKLIST_STRUCTURE:
                    for it in sect["items"]:
                        if it["id"] == item_id:
                            item_text = it["text"]
                            break
                    if item_text:
                        break

                item_text_esc = xml_escape(item_text)
                reason_esc = xml_escape(reason)

                text = f"<b>Item {item_id}:</b> {item_text_esc}<br/>"
                text += f"<font color='#CF1322'><b>Reason for non-compliance:</b> {reason_esc}</font>"

                if item_id.startswith("2.") and marketing_details:
                    text += f"<br/><b>Correct Guidelines (as per Marketing Legal.xlsx):</b><br/>"
                    for m in marketing_details:
                        text += f"&nbsp;&nbsp;&bull; Mandatory Claim: \"{xml_escape(m['claim'])}\" | Required Acceptance Criteria: \"{xml_escape(m['criteria'])}\" (Display &ge; 3.0s)<br/>"

                box_p = Paragraph(text, style_normal)
                card_table = Table([[box_p]], colWidths=[523])
                card_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FFF1F0')),
                    ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#FFA39E')),
                    ('TOPPADDING', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                    ('LEFTPADDING', (0, 0), (-1, -1), 10),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 10),
                ]))
                elements.append(KeepTogether([card_table]))
                elements.append(Spacer(1, 6))

        elements.append(Spacer(1, 10))

    # Final Pre-Upload Declaration
    decl_content = """
    <b>FINAL PRE-UPLOAD DECLARATION</b><br/><br/>
    I confirm that I have completed this checklist after finalizing the content and before uploading, and that all answers marked "Yes" accurately reflect the content in its final, ready-to-post form. I further confirm that I have reviewed and understood all documents shared with me for this engagement, including the Guardrails, campaign brief, brand guidelines, and applicable content requirements. I acknowledge that my content must comply with these requirements and that any deviation may require modification, removal, or other corrective action.<br/><br/>
    I understand that Reckitt may require immediate takedown or correction if any non-compliance is identified.
    """
    decl_table = Table([[Paragraph(decl_content, style_normal)]], colWidths=[523])
    decl_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FFFBE6')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#FFE58F')),
        ('TOPPADDING', (0, 0), (-1, -1), 10),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
        ('LEFTPADDING', (0, 0), (-1, -1), 12),
        ('RIGHTPADDING', (0, 0), (-1, -1), 12),
    ]))
    elements.append(KeepTogether([decl_table, Spacer(1, 20)]))

    # Signature Lines
    sig_data = [
        [
            Paragraph("<b>Influencer Signature</b> ____________________", style_normal),
            Paragraph("<b>Date</b> ____________________", style_normal)
        ]
    ]
    sig_table = Table(sig_data, colWidths=[300, 223])
    sig_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
    ]))
    elements.append(KeepTogether([sig_table]))

    doc.build(elements, onFirstPage=add_page_decorations, onLaterPages=add_page_decorations)


# ==========================================================
# MAIN
# ==========================================================

def process_single_reel(video_path, product, pdf_folder):
    """Process a single reel and generate its PDF."""
    shortcode = extract_shortcode(video_path)
    
    # Set up parameters
    influencer = "Unknown Influencer"
    agency = "Unknown Agency"
    campaign = product
    platform = "Instagram"
    upload_date = datetime.date.today().strftime("%d.%m.%Y")
    output_pdf = f"{shortcode}.pdf"
    
    # Set output path to appropriate PDF subfolder
    output_path = os.path.join(pdf_folder, product, output_pdf)

    # Create PDF subfolder if it doesn't exist
    os.makedirs(os.path.join(pdf_folder, product), exist_ok=True)

    # Check if PDF already exists for this shortcode (duplicate prevention)
    if os.path.exists(output_path):
        print(f"PDF '{output_path}' already exists for shortcode '{shortcode}'. Skipping...")
        return True  # Skipped due to duplicate
    
    print(f"\n{'='*60}")
    print(f"Processing reel: {video_path}")
    print(f"Product: {product}")
    print(f"Output PDF: {output_path}")
    print(f"{'='*60}")
    
    try:
        client = Groq(api_key=GROQ_API_KEY)

        # ── Step 1: Load Guidelines ──────────────────────────────
        print("Step 1: Loading Guidelines...")
        
        general_guidelines = get_guidelines(r"C:\Users\admin\Downloads\Book1 (2).xlsx")
        if not general_guidelines:
            print("Failed to load general guidelines from Book1.xlsx. Skipping this reel.")
            return False
        print(f"Loaded general guidelines ({len(general_guidelines)} chars).")

        # Determine sheet name and product_npd from product/folder name
        sheet_name = None
        product_npd = None

        if product.upper() in ["LBC", "DFC"]:
            sheet_name = "Lizol"
            product_npd = product  # LBC or DFC
        elif product.upper().startswith("DETTOL_"):
            sheet_name = "Dettol"
            # Extract subbrand after underscore (e.g., "WMC" from "Dettol_WMC")
            product_npd = product.split("_", 1)[1] if "_" in product else product
        elif product.upper() == "DETTOL":
            sheet_name = "Dettol"
            product_npd = None  # All Dettol rows, no filter
        elif product.upper().startswith("HARPIC_"):
            sheet_name = "Harpic"
            # Extract subbrand after underscore (e.g., "Flushmatic" from "Harpic_Flushmatic")
            product_npd = product.split("_", 1)[1] if "_" in product else product
        elif product.upper() == "HARPIC":
            sheet_name = "Harpic"
            product_npd = None  # All Harpic rows, no filter
        elif product.upper() == "DAL":
            sheet_name = "Dettol"
            product_npd = "DAL"  # DAL as per sheet
        elif product.upper() == "FINISH":
            sheet_name = "Finish"
            product_npd = None  # All Finish rows
        else:
            sheet_name = product  # Use product name as sheet name
            product_npd = product

        marketing_rules = get_marketing_legal_rules(
            r"C:\Users\admin\Downloads\Marketing Legal Product Rulebook.xlsx",
            product_npd,
            sheet_name
        )
        if not marketing_rules:
            print(f"Warning: No mandatory rules found in Marketing Legal.xlsx for product '{product}'")
        else:
            print(f"Loaded {len(marketing_rules)} mandatory marketing-legal rules for '{product}'.")

        # ── Step 2: Locate Video ───────────────────────────────
        print("Step 2: Locating Video...")
        
        if not os.path.exists(video_path):
            print(f"Video file not found: {video_path}. Skipping...")
            return False

        # ── Step 3: Extract Audio & Frames ──────────────────
        print("Step 3: Extracting Audio & Frames...")
        audio_path, frames_with_timestamps = process_video(video_path)

        # ── Step 4: Sarvam AI Transcription ─────────────────
        print("Step 4: Transcribing Audio (Sarvam AI)...")
        transcript_text = transcribe_audio(audio_path)

        # ── Step 5: OCR Every Frame (Tesseract) ─────────────
        print("Step 5: OCR Extraction (Tesseract — every 0.5s frame)")
        ocr_results = extract_ocr_frames(frames_with_timestamps)

        # Print summary
        print("\n--- OCR Summary ---")
        for ts, text in ocr_results.items():
            if text:
                print(f"  {ts} : {text[:120]}")

        # ── Step 5b: Generate Video Context to reduce false flags ──
        if not ocr_results:
            video_context = "OCR was unavailable. Video context based on audio transcript and visual analysis."
        else:
            video_context = generate_video_context(transcript_text, ocr_results, client)

        # ── Step 6: Audio Evaluation ─────────────────────────
        print("Step 6: Audio Evaluation...")
        audio_verdict, audio_usage, claims_spoken = evaluate_audio(
            transcript_text, general_guidelines, marketing_rules, client
        )

        # ── Step 7: Visual Evaluation (Sampled Images + OCR) ──
        print("Step 7: Visual Evaluation (Images + OCR)...")
        try:
            visual_verdict, claims_visual, criteria_timestamps, visual_usage = evaluate_visuals(frames_with_timestamps, ocr_results, general_guidelines, marketing_rules, video_context, client)
        except json.JSONDecodeError as e:
            print(f"\n[JSON Error in Step 7]: {e}")
            print(f"Skipping this reel due to JSON parsing error in visual evaluation.")
            return False  # Skip this reel
        except Exception as e:
            # Check if it's a JSON-related error
            err_msg = str(e).lower()
            if "json" in err_msg or "parse" in err_msg:
                print(f"\n[JSON/Parse Error in Step 7]: {e}")
                print(f"Skipping this reel due to JSON/parse error in visual evaluation.")
                return False  # Skip this reel
            else:
                # If it's not a JSON error, re-raise it
                raise

        # ── Step 8: Build Marketing Legal Report ─────────────
        print("Step 8: Building Marketing Legal Report (3s threshold)...")
        marketing_report, marketing_details = build_marketing_report(
            marketing_rules, claims_spoken, claims_visual, criteria_timestamps, threshold_sec=3.0
        )

        # ── Print Full Report ────────────────────────────────
        print("\n" + "=" * 60)
        print(" CONTENT MODERATION REPORT ")
        print("=" * 60)

        print("\n[AUDIO EVALUATION]")
        print("-" * 40)
        print(audio_verdict)
        print(f"\n[Token Usage - Audio] Input: {audio_usage['input_tokens']} | Output: {audio_usage['output_tokens']} | Total: {audio_usage['total_tokens']}")

        print("\n[VISUAL EVALUATION (Images + OCR)]")
        print("-" * 40)
        print(visual_verdict)
        print(f"\n[Token Usage - Visual] Input: {visual_usage['input_tokens']} | Output: {visual_usage['output_tokens']} | Total: {visual_usage['total_tokens']}")

        if marketing_report:
            print("\n[MARKETING LEGAL COMPLIANCE REPORT]")
            print("-" * 40)
            for item in marketing_report:
                print(item)

        # ── Step 9: Checklist Evaluation & PDF ───────────────
        print("Step 9: Evaluating Pre-Upload Checklist & Generating PDF...")

        checklist_results, checklist_usage = evaluate_checklist(
            transcript_text=transcript_text,
            ocr_results=ocr_results,
            audio_verdict=audio_verdict,
            visual_verdict=visual_verdict,
            marketing_report=marketing_report,
            client=client
        )

        print(f"Generating PDF at {output_path}...")
        generate_checklist_pdf(
            output_path=output_path,
            influencer=influencer,
            agency=agency,
            campaign=campaign,
            platform=platform,
            upload_date=upload_date,
            checklist_results=checklist_results,
            marketing_details=marketing_details
        )
        print(f"✓ PDF successfully generated: {output_path}")

        total_input = audio_usage['input_tokens'] + visual_usage['input_tokens'] + checklist_usage['input_tokens']
        total_output = audio_usage['output_tokens'] + visual_usage['output_tokens'] + checklist_usage['output_tokens']
        total_tokens = audio_usage['total_tokens'] + visual_usage['total_tokens'] + checklist_usage['total_tokens']

        print(f"\n[Total Token Usage] Input: {total_input} | Output: {total_output} | Total: {total_tokens}")
        print("=" * 60)
        
        return True  # Success
        
    except Exception as e:
        print(f"\nAn error occurred while processing {video_path}: {e}")
        import traceback
        traceback.print_exc()
        return False  # Failed
    finally:
        # Cleanup temp files
        if os.path.exists("temp_reel"):
            shutil.rmtree("temp_reel")
        if os.path.exists("audio.mp3"):
            os.remove("audio.mp3")


def main():
    parser = argparse.ArgumentParser(description="Reckitt Content Moderator v4 - Auto Process All Reels")
    parser.add_argument("--downloaded-dir", type=str, default="Downloaded Reels", help="Directory containing downloaded reels (default: Downloaded Reels)")
    parser.add_argument("--pdf-dir", type=str, default="PDF", help="Directory for PDF output (default: PDF)")
    args = parser.parse_args()

    downloaded_dir = args.downloaded_dir
    pdf_dir = args.pdf_dir

    # Create PDF folder structure
    os.makedirs(pdf_dir, exist_ok=True)

    print("=" * 60)
    print("RECKITT CONTENT MODERATOR - AUTO PROCESS MODE")
    print("=" * 60)
    print(f"Downloaded Reels Directory: {downloaded_dir}")
    print(f"PDF Output Directory: {pdf_dir}")
    print("=" * 60)

    if not GROQ_API_KEY:
        print("Error: GROQ_API_KEY environment variable not set.")
        sys.exit(1)

    if not SARVAM_API_KEY:
        print("Error: SARVAM_API_KEY environment variable not set.")
        sys.exit(1)

    # Find all reel files in all subfolders (limit 4 per folder)
    reels_to_process = []
    LIMIT_PER_FOLDER = None

    # Use current directory if downloaded_dir doesn't exist
    if not os.path.exists(downloaded_dir):
        print(f"Downloaded directory {downloaded_dir} does not exist.")
        print("Using current directory instead...")
        downloaded_dir = "."

    if os.path.exists(downloaded_dir):
        for folder_name in os.listdir(downloaded_dir):
            folder_path = os.path.join(downloaded_dir, folder_name)
            if os.path.isdir(folder_path) and folder_name != "PDF":  # Skip PDF folder
                print(f"\nScanning {folder_path}...")
                mp4_files = [f for f in os.listdir(folder_path) if f.endswith('.mp4')]
                print(f"Found {len(mp4_files)} MP4 files in {folder_name} folder")

                # Limit to 4 files per folder
                mp4_files = mp4_files[:LIMIT_PER_FOLDER]
                print(f"Processing {len(mp4_files)} files (limited to {LIMIT_PER_FOLDER} per folder)")

                for mp4_file in mp4_files:
                    video_path = os.path.join(folder_path, mp4_file)
                    reels_to_process.append((video_path, folder_name))
    else:
        print(f"Error: Directory {downloaded_dir} does not exist.")
        sys.exit(1)

    if not reels_to_process:
        print("\nNo reels found to process. Exiting.")
        sys.exit(0)

    print(f"\nTotal reels to process: {len(reels_to_process)}")
    print("=" * 60)

    # Process each reel
    results = {
        "total": len(reels_to_process),
        "success": 0,
        "failed": 0,
        "skipped": 0
    }

    for idx, (video_path, brand) in enumerate(reels_to_process, 1):
        print(f"\n[{idx}/{results['total']}] Processing {brand} reel...")
        
        result = process_single_reel(video_path, brand, pdf_dir)
        
        if result is True:
            # Check if it was skipped (duplicate) or successful
            shortcode = extract_shortcode(video_path)
            output_path = os.path.join(pdf_dir, brand, f"{shortcode}.pdf")
            if os.path.exists(output_path):
                # If PDF exists, it was skipped
                results["skipped"] += 1
            else:
                results["success"] += 1
        else:
            results["failed"] += 1

    # Final summary
    print("\n" + "=" * 60)
    print("PROCESSING SUMMARY")
    print("=" * 60)
    print(f"Total reels: {results['total']}")
    print(f"Successfully processed: {results['success']}")
    print(f"Skipped (duplicates): {results['skipped']}")
    print(f"Failed: {results['failed']}")
    print("=" * 60)


if __name__ == "__main__":
    main()

