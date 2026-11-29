import json
import os

import boto3
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

def _api_key() -> str:
    key = os.getenv("GOOGLE_API_KEY")
    secret_arn = os.getenv("GEMINI_API_SECRET_ARN")
    if secret_arn:
        response = boto3.client("secretsmanager").get_secret_value(SecretId=secret_arn)
        secret = response.get("SecretString", "")
        try:
            secret_data = json.loads(secret)
        except json.JSONDecodeError:
            key = secret
        else:
            key = secret_data.get("GOOGLE_API_KEY") if isinstance(secret_data, dict) else secret
    if not key:
        raise RuntimeError("Set GOOGLE_API_KEY locally or GEMINI_API_SECRET_ARN in Lambda.")
    return key.strip()


_client = None


def _model_client():
    global _client
    if _client is None:
        _client = genai.Client(api_key=_api_key())
    return _client


def ask_gemini(prompt: str) -> str:
    response = _model_client().models.generate_content(
        model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        contents=prompt,
    )
    return response.text or ""


def ask_gemini_json(prompt: str) -> str:
    response = _model_client().models.generate_content(
        model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    return response.text or "{}"


