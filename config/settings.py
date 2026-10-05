import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env file
env_path = Path(__file__).resolve().parent.parent / '.env'
load_dotenv(dotenv_path=env_path)

class Settings:
    # GoLogin / Chrome Session Toggle
    USE_GOLOGIN = os.getenv("USE_GOLOGIN", "False").lower() in ("true", "1", "yes")

    # GoLogin Configuration
    GOLOGIN_API_KEY = os.getenv("GOLOGIN_API_KEY", "")
    GOLOGIN_PROFILE_ID = os.getenv("GOLOGIN_PROFILE_ID", "")
    GOLOGIN_LOCAL_API_PORT = int(os.getenv("GOLOGIN_LOCAL_API_PORT", 36912))

    # Seller Central: extension (manually opened GoLogin profile), gologin
    # (official API launch), or selenium (reuse the local Chrome driver).
    SELLER_CENTRAL_MODE = os.getenv(
        "SELLER_CENTRAL_MODE", "gologin" if USE_GOLOGIN else "selenium"
    ).strip().lower()
    SELLER_EXTENSION_HOST = os.getenv("SELLER_EXTENSION_HOST", "127.0.0.1")
    SELLER_EXTENSION_PORT = int(os.getenv("SELLER_EXTENSION_PORT", os.getenv("SELLER_PORT", 8766)))
    SELLER_EXTENSION_TIMEOUT = int(os.getenv("SELLER_EXTENSION_TIMEOUT", os.getenv("SELLER_TIMEOUT", 240)))

    # Standard Chrome Profile Path (for Business Prime login session)
    BUSINESS_BROWSER_MODE = os.getenv("BUSINESS_BROWSER_MODE", "selenium").strip().lower()
    CHROME_PROFILE_PATH = os.getenv("CHROME_PROFILE_PATH", "")
    BUSINESS_EXTENSION_HOST = os.getenv("BUSINESS_EXTENSION_HOST", "127.0.0.1")
    BUSINESS_EXTENSION_PORT = int(os.getenv("BUSINESS_EXTENSION_PORT", os.getenv("BUSINESS_PORT", 8765)))
    BUSINESS_EXTENSION_TIMEOUT = int(os.getenv("BUSINESS_EXTENSION_TIMEOUT", os.getenv("BUSINESS_TIMEOUT", 240)))

    # Logged-in source-stock extension.
    SOURCE_STOCK_ENABLED = os.getenv("SOURCE_STOCK_ENABLED", os.getenv("SPR_STOCK_ENABLED", "False")).lower() in ("true", "1", "yes")
    SOURCE_EXTENSION_HOST = os.getenv("SOURCE_EXTENSION_HOST", os.getenv("SPR_EXTENSION_HOST", "127.0.0.1"))
    SOURCE_EXTENSION_PORT = int(os.getenv("SOURCE_EXTENSION_PORT", os.getenv("SPR_EXTENSION_PORT", os.getenv("SOURCE_PORT", os.getenv("SPR_PORT", 8767)))))
    SOURCE_EXTENSION_TIMEOUT = int(os.getenv("SOURCE_EXTENSION_TIMEOUT", os.getenv("SPR_EXTENSION_TIMEOUT", os.getenv("SOURCE_TIMEOUT", os.getenv("SPR_TIMEOUT", 120)))))

    # Sheets Configuration
    SPREADSHEET_ID = os.getenv("SPREADSHEET_ID", "")
    SHEET_NAME = os.getenv("SHEET_NAME", "Mega SP Richard")
    GOOGLE_APPLICATION_CREDENTIALS = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials.json")

    # Amazon Seller Central Configuration (optional, if using Selenium login)
    SELLER_CENTRAL_EMAIL = os.getenv("SELLER_CENTRAL_EMAIL", "")
    SELLER_CENTRAL_PASSWORD = os.getenv("SELLER_CENTRAL_PASSWORD", "")

    # Pricing Rules / Defaults
    DRY_RUN = os.getenv("DRY_RUN", "True").lower() in ("true", "1", "yes")
    OWN_SELLER_NAME = os.getenv("OWN_SELLER_NAME", "").strip()
    TARGET_ROI = float(os.getenv("TARGET_ROI", os.getenv("TARGET_ROI_PERCENT", 2.0)))
    MIN_MARGIN = float(os.getenv("MIN_MARGIN", os.getenv("MINIMUM_MARGIN_PERCENT", 1.6)))
    AMAZON_REFERRAL_FEE_PCT = float(os.getenv("AMAZON_REFERRAL_FEE_PCT", os.getenv("REFERRAL_FEE_PERCENT", 15.0)))
    SHIPPING_COST_PER_ITEM = float(os.getenv("SHIPPING_COST_PER_ITEM", 0.0))

    # Inventory / Quantity Rules
    # Minimum sellable source units after applying the multiplier before the bot
    # treats a product as out-of-stock and sets Seller Central FBM qty to 0.
    MIN_SOURCE_UNITS = int(os.getenv("MIN_SOURCE_UNITS", os.getenv("MIN_SPR_UNITS", 50)))
    # Divisor applied to source units to derive the conservative FBM listing qty.
    # e.g. 2 means we list half of available source units.
    INVENTORY_SAFETY_DIVISOR = int(os.getenv("INVENTORY_SAFETY_DIVISOR", os.getenv("SAFETY_DIVISOR", 2)))
    # Maximum number of B2B quantity-discount tiers to apply per listing.
    MAX_DISCOUNT_TIERS = int(os.getenv("MAX_DISCOUNT_TIERS", 5))
    # Maximum quantity the bot will check in the Amazon Business Prime offers panel.
    MAX_QUANTITY_CHECK = int(os.getenv("MAX_QUANTITY_CHECK", os.getenv("MAX_QTY_CHECK", 30)))

    def validate(self, dry_run: bool) -> None:
        """Fail early on configuration that would produce unsafe partial runs."""
        errors = []
        if not self.SPREADSHEET_ID:
            errors.append("SPREADSHEET_ID is required")
        if not self.SHEET_NAME:
            errors.append("SHEET_NAME is required")
        if self.BUSINESS_BROWSER_MODE not in ("extension", "selenium"):
            errors.append("BUSINESS_BROWSER_MODE must be 'extension' or 'selenium'")
        if self.BUSINESS_BROWSER_MODE == "selenium":
            if not self.CHROME_PROFILE_PATH:
                errors.append("CHROME_PROFILE_PATH is required for Selenium Amazon Business mode")
            elif not Path(self.CHROME_PROFILE_PATH).expanduser().exists():
                errors.append(f"CHROME_PROFILE_PATH does not exist: {self.CHROME_PROFILE_PATH}")
        else:
            if self.BUSINESS_EXTENSION_HOST not in ("127.0.0.1", "localhost"):
                errors.append("BUSINESS_EXTENSION_HOST must be localhost")
            if not 1 <= self.BUSINESS_EXTENSION_PORT <= 65535:
                errors.append("BUSINESS_EXTENSION_PORT must be a valid TCP port")
            if self.BUSINESS_EXTENSION_TIMEOUT < 30:
                errors.append("BUSINESS_EXTENSION_TIMEOUT must be at least 30 seconds")
        if self.SELLER_CENTRAL_MODE not in ("extension", "gologin", "selenium"):
            errors.append(
                "SELLER_CENTRAL_MODE must be 'extension', 'gologin', or 'selenium'"
            )
        elif self.SELLER_CENTRAL_MODE == "extension":
            if self.SELLER_EXTENSION_HOST not in ("127.0.0.1", "localhost"):
                errors.append("SELLER_EXTENSION_HOST must be localhost")
            if not 1 <= self.SELLER_EXTENSION_PORT <= 65535:
                errors.append("SELLER_EXTENSION_PORT must be a valid TCP port")
            if self.SELLER_EXTENSION_PORT == self.BUSINESS_EXTENSION_PORT:
                errors.append("Seller and Business extensions must use different ports")
            if self.SELLER_EXTENSION_TIMEOUT < 30:
                errors.append("SELLER_EXTENSION_TIMEOUT must be at least 30 seconds")
        elif (
            not dry_run
            and self.SELLER_CENTRAL_MODE == "selenium"
            and self.BUSINESS_BROWSER_MODE == "extension"
        ):
            errors.append(
                "Seller Central Selenium mode needs a Selenium Business browser session"
            )
        if self.SOURCE_STOCK_ENABLED:
            if self.SELLER_CENTRAL_MODE != "extension":
                errors.append("Source stock synchronization requires SELLER_CENTRAL_MODE=extension")
            if self.SOURCE_EXTENSION_HOST not in ("127.0.0.1", "localhost"):
                errors.append("SOURCE_EXTENSION_HOST must be localhost")
            if not 1 <= self.SOURCE_EXTENSION_PORT <= 65535:
                errors.append("SOURCE_EXTENSION_PORT must be a valid TCP port")
            if self.SOURCE_EXTENSION_PORT in {
                self.BUSINESS_EXTENSION_PORT, self.SELLER_EXTENSION_PORT
            }:
                errors.append("Source, Business, and Seller extension ports must be different")
            if self.SOURCE_EXTENSION_TIMEOUT < 30:
                errors.append("SOURCE_EXTENSION_TIMEOUT must be at least 30 seconds")
        if self.TARGET_ROI < 0:
            errors.append("TARGET_ROI cannot be negative")
        if self.MIN_MARGIN < 0:
            errors.append("MIN_MARGIN cannot be negative")
        if not 0 <= self.AMAZON_REFERRAL_FEE_PCT < 100:
            errors.append("AMAZON_REFERRAL_FEE_PCT must be between 0 and 100")
        if not dry_run and self.SELLER_CENTRAL_MODE == "gologin":
            if not self.GOLOGIN_API_KEY:
                errors.append("GOLOGIN_API_KEY is required for a live GoLogin run")
            if not self.GOLOGIN_PROFILE_ID:
                errors.append("GOLOGIN_PROFILE_ID is required for a live GoLogin run")
        if errors:
            raise ValueError("Invalid configuration: " + "; ".join(errors))

settings = Settings()
