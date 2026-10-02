import os
import json
import logging
from typing import Dict, Any, Optional

logger = logging.getLogger("bot.ai_helper")

class HuggingFaceAIHelper:
    """
    Intelligent AI Helper using Hugging Face models.
    Called at startup (to resolve/repair Google Sheet formulas when API returns partial or static values)
    and remembers them in memory for all remaining products throughout the run.
    Zero LLM calls during per-product repricing execution.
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
            logger.info("No HUGGINGFACE_API_TOKEN configured.")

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
            logger.warning(f"Hugging Face formula parsing encountered an issue: {exc}")
            return {}

    def resolve_or_repair_formulas(
        self,
        raw_formulas: Dict[str, str],
        sample_row: int = 1282,
        target_roi_pct: float = 2.0,
        referral_fee_pct: float = 15.0,
    ) -> Dict[str, str]:
        """
        If the Google Sheets API is not working perfectly (or cells in sample row contain
        static values like 'N/A' for base price / landed cost), use LLM to interpret, complete,
        and normalize the formula set for the bot to remember in memory for all remaining products.
        """
        if not self.client:
            logger.info("Hugging Face client not available; using standard sheet formula defaults.")
            return {}

        prompt = f"""You are an expert Google Sheets formula and Amazon repricer financial engine.
The user's active Google Sheet starting at row {sample_row} produced these formula extractions:
{json.dumps(raw_formulas, indent=2)}

Sheet Column Definitions:
- Col N: Target Base Price
- Col R: Source Cost
- Col S: Landed Cost (Cost + Shipping)
- Col U: Base ROI
- Col AF: Profit
- Col AG: Margin
- Col AH: Tier ROI

Requirements:
- Target ROI is {target_roi_pct}%
- Amazon referral fee is {referral_fee_pct}%
- Complete any missing or blank formula ('N/A' or '') to ensure a full mathematical formula set.

Return ONLY a valid JSON object with the completed formula strings for row {sample_row}:
{{
  "N_base_price": "=(S{sample_row}*(1+{target_roi_pct/100.0:.2f}))/(1-{referral_fee_pct/100.0:.2f})",
  "S_landed_cost": "=R{sample_row}+shipping",
  "U_base_roi": "=Q{sample_row}-T{sample_row}",
  "AF_profit": "=N{sample_row}*(1-{referral_fee_pct/100.0:.2f})-S{sample_row}",
  "AG_margin": "=AF{sample_row}/N{sample_row}",
  "AH_tier_roi": "=(AC{sample_row}-AD{sample_row})/AC{sample_row}",
  "target_roi_pct": {target_roi_pct},
  "amazon_fee_pct": {referral_fee_pct},
  "formula_summary": "Explanation of formulas"
}}
JSON format only:"""

        try:
            logger.info("Using LLM (Qwen/Qwen2.5-Coder-7B-Instruct) to resolve and complete Google Sheet formulas...")
            response = self.client.chat.completions.create(
                model="Qwen/Qwen2.5-Coder-7B-Instruct",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=450,
                temperature=0.1,
            )
            content = response.choices[0].message.content.strip()
            if "```" in content:
                content = content.split("```")[1]
                if content.startswith("json"):
                    content = content[4:]
                content = content.strip()
            parsed = json.loads(content)
            logger.info("LLM successfully resolved and repaired formulas: %s", parsed)
            
            result = {}
            for k in ["N_base_price", "S_landed_cost", "U_base_roi", "AF_profit", "AG_margin", "AH_tier_roi"]:
                if parsed.get(k):
                    result[k] = str(parsed[k]).strip()
            return result
        except Exception as exc:
            logger.warning(f"LLM formula resolution encountered an error: {exc}")
            return {}

    def extract_source_selectors(self, html_snippet: str, user_notes: str = "") -> Dict[str, str]:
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
            logger.warning(f"Selector extraction error: {exc}")
            return {}
