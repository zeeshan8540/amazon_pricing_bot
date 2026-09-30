import os
import json
import logging
from typing import Dict, Any, Optional

logger = logging.getLogger("bot.ai_helper")

class HuggingFaceAIHelper:
    """
    Intelligent AI Helper using Hugging Face models.
    Called ONLY at startup (for dynamic formula parsing) and when a new supplier is configured.
    Zero LLM calls during repricing execution runs.
    """
    def __init__(self, api_token: Optional[str] = None):
        self.api_token = api_token or os.getenv("HUGGINGFACE_API_TOKEN", "")
        self.client = None
        if self.api_token:
            try:
                from huggingface_hub import InferenceClient
                self.client = InferenceClient(api_key=self.api_token)
                logger.info("Hugging Face AI Client initialized successfully.")
            except Exception as exc:
                logger.warning(f"Could not initialize Hugging Face InferenceClient: {exc}")
        else:
            logger.info("No HUGGINGFACE_API_TOKEN configured. Using native local formula evaluator.")

    def parse_sheet_formulas(self, raw_formulas: Dict[str, str]) -> Dict[str, Any]:
        """
        Interprets Google Sheet formula strings at startup into clean pricing parameters.
        """
        if not self.client or not raw_formulas:
            return {}

        prompt = f"""You are a financial logic and Google Sheets formula parser.
Analyze these formulas extracted from the active Google Sheet:
{json.dumps(raw_formulas, indent=2)}

Extract the financial parameters and formulas. Return ONLY a valid JSON object with:
- "target_roi_pct": Target ROI percentage (e.g., 2.0)
- "amazon_fee_pct": Referral fee percentage (e.g., 15.0)
- "floor_price_multiplier": Multiplier applied to landed cost S (e.g., 1.2 or 0.9816+0.2184)
- "formula_summary": Short human-readable summary of how ROI and floor price are calculated

JSON format only:"""

        try:
            logger.info("Querying Hugging Face LLM (Qwen/Qwen2.5-Coder-7B-Instruct) for dynamic formula understanding...")
            response = self.client.chat.completions.create(
                model="Qwen/Qwen2.5-Coder-7B-Instruct",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=400,
                temperature=0.1,
            )
            content = response.choices[0].message.content.strip()
            if "```" in content:
                content = content.split("```")[1]
                if content.startswith("json"):
                    content = content[4:]
                content = content.strip()
            parsed = json.loads(content)
            logger.info("Hugging Face successfully parsed sheet formulas: %s", parsed)
            return parsed
        except Exception as exc:
            logger.warning(f"Hugging Face formula parsing encountered an issue (using native defaults): {exc}")
            return {}

    def extract_source_selectors(self, html_snippet: str, user_notes: str = "") -> Dict[str, str]:
        """
        One-time extraction of CSS selectors when a new supplier website is added.
        """
        if not self.client:
            return {}

        prompt = f"""You are a web scraping selector generator.
Analyze this supplier HTML snippet and user hints: "{user_notes}".

Find the CSS selectors for:
- "price": Price element selector
- "stock": Stock/inventory status element selector
- "sku": Item / SKU code selector
- "title": Product title selector

HTML Snippet:
{html_snippet[:3500]}

Return ONLY a valid JSON object mapping keys to CSS selector strings:"""

        try:
            logger.info("Querying Hugging Face LLM for supplier selector mapping...")
            response = self.client.chat.completions.create(
                model="Qwen/Qwen2.5-Coder-7B-Instruct",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=300,
                temperature=0.1,
            )
            content = response.choices[0].message.content.strip()
            if "```" in content:
                content = content.split("```")[1]
                if content.startswith("json"):
                    content = content[4:]
                content = content.strip()
            return json.loads(content)
        except Exception as exc:
            logger.warning(f"Hugging Face selector generation failed: {exc}")
            return {}
