import os
import time
import logging
import re
from datetime import datetime
from urllib.parse import urlparse
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from core.scraper.parsers import clean_price, parse_base_price
from typing import Dict, Any, List

logger = logging.getLogger("bot.scraper")

def clean_seller_name(val: str) -> str:
    """Cleans seller name by removing parenthetical ratings, sold by prefixes, and extra whitespace."""
    if not val:
        return "Amazon"
    val = " ".join(val.split()).strip()
    val_lower = val.lower()
    if "sold by" in val_lower:
        idx = val_lower.find("sold by")
        val = val[idx + 7:].strip()
    if "(" in val:
        val = val.split("(")[0].strip()
    if val.endswith("."):
        val = val[:-1].strip()
    return " ".join(val.split()).strip()

class BusinessPrimeScraper:
    def __init__(self, driver: webdriver.Chrome):
        self.driver = driver
        self.base_url = "https://www.amazon.com"

    def navigate_to_asin(self, asin: str, link: str = "") -> bool:
        """Navigate to the Amazon detail page without adding currency parameters."""
        asin = str(asin).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{10}", asin):
            logger.error(f"Invalid ASIN format: {asin!r}")
            return False
        url = link if link else f"{self.base_url}/dp/{asin}"
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").lower()
        if parsed.scheme not in ("http", "https") or not (
            hostname == "amazon.com" or hostname.endswith(".amazon.com")
        ):
            logger.error(f"Refusing non-Amazon product URL for ASIN {asin}")
            return False
        
        logger.info(f"Navigating to detail URL: {url}")
        try:
            self.driver.get(url)
            WebDriverWait(self.driver, 10).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            return True
        except Exception as e:
            logger.error(f"Failed to navigate to {url}: {e}")
            return False

    def set_us_zip_code(self, zip_code: str = "77713") -> bool:
        """Sets the Amazon delivery location zip code to ensure US domestic pricing."""
        try:
            # Check current location text
            try:
                location_el = WebDriverWait(self.driver, 3).until(
                    EC.presence_of_element_located((By.ID, "glow-ingress-line2"))
                )
                location_text = location_el.text
                if zip_code in location_text or "77713" in location_text:
                    logger.info(f"Amazon delivery location is already correct: {location_text}")
                    return True
            except Exception:
                location_text = ""

            logger.info(f"Amazon location currently '{location_text}'. Updating location to US Zip Code {zip_code}...")
            
            # Click the location picker
            picker = WebDriverWait(self.driver, 5).until(
                EC.element_to_be_clickable((By.ID, "nav-global-location-slot"))
            )
            picker.click()
            time.sleep(1.5)
            
            # Enter zip code in popover
            zip_input = WebDriverWait(self.driver, 5).until(
                EC.element_to_be_clickable((By.ID, "GLUXZipUpdateInput"))
            )
            zip_input.clear()
            zip_input.send_keys(zip_code)
            
            # Click Apply
            apply_btn = WebDriverWait(self.driver, 5).until(
                EC.element_to_be_clickable((By.ID, "GLUXZipUpdate"))
            )
            apply_btn.click()
            time.sleep(2.0)
            
            # Refresh page to apply location change
            self.driver.refresh()
            time.sleep(2.0)
            
            # Verify update
            location_text = self.driver.find_element(By.ID, "glow-ingress-line2").text
            logger.info(f"Successfully updated Amazon location: {location_text}")
            return True
        except Exception as e:
            logger.warning(f"Could not automatically set US zip code: {e}")
            return False

    def check_auth_or_captcha(self) -> str:
        """
        Checks if the page is currently showing a captcha, login page, or error.
        Returns 'OK', 'CAPTCHA', 'LOGIN', or 'ERROR'.
        """
        title = self.driver.title.lower()
        body_text = self.driver.find_element(By.TAG_NAME, "body").text.lower()

        if "captcha" in title or "robot check" in title or "type the characters" in body_text:
            logger.warning("Amazon CAPTCHA detected!")
            return "CAPTCHA"

        if "sign in" in title or "signin" in title or "sign-in" in title or "enter your email" in body_text:
            logger.warning("Amazon Login prompt detected! Login session may have expired.")
            return "LOGIN"

        if "sorry! we couldn't find that page" in title or "page not found" in body_text:
            logger.warning("Product page not found (404).")
            return "NOT_FOUND"

        return "OK"

    def get_active_price(self, price_selectors) -> float:
        """Scrapes the active price from the buy box."""
        for by, selector in price_selectors:
            try:
                elements = self.driver.find_elements(by, selector)
                for el in elements:
                    val = clean_price(el.get_attribute("textContent"))
                    if val > 0:
                        return val
            except Exception:
                continue
        return 0.0

    def get_seller_name(self) -> str:
        """Extracts the seller name from the active buy box."""
        seller_selectors = [
            (By.CSS_SELECTOR, "#merchant-info a"),
            (By.CSS_SELECTOR, "a[href*='/sp?seller=']"),
            (By.CSS_SELECTOR, "a[id*='sellerProfileTriggerId']"),
            (By.ID, "merchant-info"),
            (By.CSS_SELECTOR, "#tabular-buybox .tabular-buybox-text[data-behavior='delivery-options-merchant-name']"),
            (By.CSS_SELECTOR, "#tabular-buybox-container .tabular-buybox-text"),
            (By.CSS_SELECTOR, "#sellerProfileTriggerId")
        ]
        for by, selector in seller_selectors:
            try:
                el = self.driver.find_element(by, selector)
                text = " ".join(el.get_attribute("textContent").split()).strip()
                if text:
                    return clean_seller_name(text)
            except Exception:
                continue
        return "Amazon"

    def open_direct_offers_panel(self, asin: str) -> bool:
        """Open Amazon's AOD side panel when the detail page has no offer link."""
        aod_url = (
            f"{self.base_url}/dp/{asin}/ref=olp-opf-redir?"
            "aod=1&th=1"
        )
        logger.info(
            "No usable buying-options/free-shipping control was found. "
            "Opening the direct offers-panel URL: %s",
            aod_url,
        )
        try:
            self.driver.get(aod_url)
            WebDriverWait(self.driver, 12).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            if self.check_auth_or_captcha() != "OK":
                return False
            panel = WebDriverWait(self.driver, 12).until(
                EC.visibility_of_element_located((By.ID, "aod-offer-list"))
            )
            if panel.is_displayed():
                logger.info("Offers side panel opened through the direct AOD URL.")
                return True
        except Exception as error:
            logger.warning("Direct offers-panel URL did not open the AOD panel: %s", error)
        return False

    def scrape_asin_details(
        self, asin: str, link: str = "", max_quantity: int = 30
    ) -> Dict[str, Any]:
        """
        Scrapes detail price, quantity discount ranges, and seller names.
        """
        max_quantity = max(1, min(30, int(max_quantity)))
        result = {
            "asin": asin,
            "status": "FAILED",
            "price": 0.0,
            "b2b_tiers": [],
            "observations": [],
            "scan_complete": False,
            "screenshot_path": "",
            "error_msg": ""
        }

        if not self.navigate_to_asin(asin, link):
            result["error_msg"] = "Navigation failed"
            return result

        # Anti-bot delay
        time.sleep(1.5)

        # Automatically adjust delivery location to US Zip Code 77713
        if not self.set_us_zip_code("77713"):
            result["error_msg"] = "Could not verify the required delivery location (77713)"
            result["screenshot_path"] = self.capture_error_screenshot(
                asin, "location_error"
            )
            return result

        # Check status
        status = self.check_auth_or_captcha()
        if status != "OK":
            result["status"] = status
            result["error_msg"] = f"Verification block: {status}"
            result["screenshot_path"] = self.capture_error_screenshot(asin, status.lower())
            return result

        try:
            price_selectors = [
                (By.CSS_SELECTOR, "#price_inside_buybox"),
                (By.CSS_SELECTOR, "#newBuyBoxPrice"),
                (By.CSS_SELECTOR, "#corePrice_desktop .a-price .a-offscreen"),
                (By.CSS_SELECTOR, "#corePrice_feature_div .a-price .a-offscreen"),
                (By.CSS_SELECTOR, "#apex_desktop .a-price .a-offscreen"),
                (By.CSS_SELECTOR, ".a-price .a-offscreen"),
                (By.CSS_SELECTOR, ".a-color-price")
            ]

            # 1. Check if we need to open the "See All Buying Options" or "Other Sellers" side panel
            side_panel_selectors = [
                "a[href*='buyingOptions']",
                "#buybox-seeAllBuyingOffer",
                "#buybox-seeAllBuyingOffer-announce",
                "//*[contains(text(), 'See All Buying Options')]",
                "#olpLinkWidget_feature_div a",
                "a[href*='olp']",
                "//*[contains(text(), 'other sellers on Amazon')]",
                "//*[contains(text(), 'New (') and contains(text(), 'from')]"
            ]

            is_side_sheet = False
            for sel in side_panel_selectors:
                try:
                    if sel.startswith("//"):
                        el = self.driver.find_element(By.XPATH, sel)
                    else:
                        el = self.driver.find_element(By.CSS_SELECTOR, sel)
                    if el.is_displayed():
                        logger.info(f"Opening offers side panel via: {sel}")
                        self.driver.execute_script("arguments[0].scrollIntoView(true);", el)
                        time.sleep(1.0)
                        el.click()
                        time.sleep(3.0) # Wait for slide transition
                        
                        # Verify if the side panel actually opened and is visible
                        try:
                            side_panel = self.driver.find_element(By.ID, "aod-offer-list")
                            if side_panel.is_displayed():
                                is_side_sheet = True
                                logger.info("Offers side panel opened successfully.")
                                break
                        except Exception:
                            logger.info("Clicked link but offers side panel did not open. Trying next selector.")
                            continue
                except Exception:
                    continue

            # A single-seller product can show only the normal buy box, with
            # no clickable Free Delivery/Buying Options control. Amazon still
            # exposes its offers sheet through the ASIN-specific AOD URL.
            if not is_side_sheet:
                is_side_sheet = self.open_direct_offers_panel(asin)

            # Quantities list to test
            test_qtys = list(range(2, max_quantity + 1))

            if is_side_sheet:
                # ----------------------------------------------------
                # SIDE PANEL (AOD) AUTOMATION
                # ----------------------------------------------------
                logger.info("Automating quantity check inside offers side panel...")
                
                # Fetch initial lowest offer at Qty 1
                offers = self.driver.find_elements(By.CSS_SELECTOR, "#aod-pinned-offer, #aod-offer")
                if not offers:
                    logger.warning("No offers found in side panel.")
                    result["error_msg"] = "Empty side panel offers list"
                    return result
                
                # Scrape base price from first offer in side sheet
                base_price = 0.0
                first_offer = offers[0]
                for p_sel in [".a-price .a-offscreen", ".a-price", ".a-color-price"]:
                    try:
                        p_el = first_offer.find_element(By.CSS_SELECTOR, p_sel)
                        base_price = clean_price(p_el.get_attribute("textContent"))
                        if base_price > 0:
                            break
                    except:
                        continue

                if base_price == 0.0:
                    base_price = parse_base_price(self.driver.page_source)

                if base_price == 0.0:
                    result["error_msg"] = "Base price not found in side panel"
                    return result

                # Scrape base seller name
                base_seller = "Amazon"
                for s_sel in [
                    "#aod-offer-soldBy a[href*='seller']",
                    "#aod-offer-soldBy a",
                    "a[href*='/sp?seller=']",
                    "a[id*='sellerProfileTriggerId']",
                    "#aod-offer-soldBy",
                    "[id*='soldBy']",
                ]:
                    try:
                        s_el = first_offer.find_element(By.CSS_SELECTOR, s_sel)
                        text = s_el.get_attribute("textContent").strip()
                        if text:
                            base_seller = clean_seller_name(text)
                            break
                    except:
                        continue

                result["price"] = base_price
                result["status"] = "SUCCESS"
                result["seller"] = base_seller

                current_tier = {
                    "start_qty": 1,
                    "end_qty": 1,
                    "price": base_price,
                    "seller": base_seller
                }
                all_ranges = [current_tier]
                observations = [{
                    "qty": 1, "price": base_price, "seller": base_seller
                }]

                # Loop through B2B test quantities in side panel
                for qty in test_qtys:
                    try:
                        # Re-locate side sheet input element to avoid stale state
                        input_el = self.driver.find_element(By.ID, "aod-qty-selector")
                        logger.info(f"Typing Qty {qty} into side panel input box...")
                        input_el.clear()
                        input_el.send_keys(Keys.CONTROL + "a")
                        input_el.send_keys(Keys.BACKSPACE)
                        input_el.send_keys(str(qty))
                        input_el.send_keys(Keys.ENTER)
                        time.sleep(2.5) # Wait for panel content reload

                        # Fetch re-rendered offers list
                        offers = self.driver.find_elements(By.CSS_SELECTOR, "#aod-pinned-offer, #aod-offer")
                        if offers:
                            first_offer = offers[0]
                            
                            # Extract price
                            price = 0.0
                            for p_sel in [".a-price .a-offscreen", ".a-price", ".a-color-price"]:
                                try:
                                    p_el = first_offer.find_element(By.CSS_SELECTOR, p_sel)
                                    price = clean_price(p_el.get_attribute("textContent"))
                                    if price > 0:
                                        break
                                except:
                                    continue
                                    
                            # Extract seller
                            seller = "Amazon"
                            for s_sel in [
                                "#aod-offer-soldBy a[href*='seller']",
                                "#aod-offer-soldBy a",
                                "a[href*='/sp?seller=']",
                                "a[id*='sellerProfileTriggerId']",
                                "#aod-offer-soldBy",
                                "[id*='soldBy']",
                            ]:
                                try:
                                    s_el = first_offer.find_element(By.CSS_SELECTOR, s_sel)
                                    text = s_el.get_attribute("textContent").strip()
                                    if text:
                                        seller = clean_seller_name(text)
                                        break
                                except:
                                    continue

                            if price > 0:
                                observations.append({
                                    "qty": qty, "price": price, "seller": seller
                                })
                                if price == current_tier["price"] and seller == current_tier["seller"]:
                                    current_tier["end_qty"] = qty
                                else:
                                    current_tier = {
                                        "start_qty": qty,
                                        "end_qty": qty,
                                        "price": price,
                                        "seller": seller
                                    }
                                    all_ranges.append(current_tier)
                                    logger.info(f"Price Change in Side Panel at Qty {qty}: ${price:.2f} by '{seller}'")
                                    if len(all_ranges) - 1 >= 5:
                                        logger.info(f"Reached 5 price changes in side panel at Qty {qty}; stopping quantity check early.")
                                        break
                    except Exception as loop_err:
                        logger.warning(f"Error checking Qty {qty} in side panel: {loop_err}")

                # Restore side panel quantity to 1
                try:
                    input_el = self.driver.find_element(By.ID, "aod-qty-selector")
                    input_el.clear()
                    input_el.send_keys(Keys.CONTROL + "a")
                    input_el.send_keys(Keys.BACKSPACE)
                    input_el.send_keys("1")
                    input_el.send_keys(Keys.ENTER)
                    time.sleep(1.0)
                except Exception:
                    pass

            else:
                # ----------------------------------------------------
                # STANDARD MAIN PAGE WIDGET AUTOMATION
                # ----------------------------------------------------
                logger.info("Automating quantity check on main page...")
                base_price = self.get_active_price(price_selectors)
                if base_price == 0.0:
                    base_price = parse_base_price(self.driver.page_source)

                if base_price == 0.0:
                    logger.warning(f"Could not scrape base price for ASIN {asin}. Flagging for review.")
                    result["error_msg"] = "Base price not found"
                    result["screenshot_path"] = self.capture_error_screenshot(asin, "no_price")
                    return result

                base_seller = self.get_seller_name()
                result["price"] = base_price
                result["status"] = "SUCCESS"
                result["seller"] = base_seller

                # Check dropdown selector quantities
                try:
                    select_el = self.driver.find_element(By.ID, "quantity")
                    select = Select(select_el)
                    dropdown_values = [int(opt.get_attribute("value")) for opt in select.options if opt.get_attribute("value").isdigit()]
                    if dropdown_values:
                        test_qtys = [
                            v for v in dropdown_values
                            if v > 1 and v <= max_quantity
                        ]
                except Exception:
                    pass

                logger.info(f"Quantities to check: {test_qtys}")

                current_tier = {
                    "start_qty": 1,
                    "end_qty": 1,
                    "price": base_price,
                    "seller": base_seller
                }
                all_ranges = [current_tier]
                observations = [{
                    "qty": 1, "price": base_price, "seller": base_seller
                }]

                input_selectors = [
                    "input[id*='quantityTextInput']",
                    "input.quantity-text-input-with-label",
                    "input[name*='quantity']"
                ]

                for qty in test_qtys:
                    # Re-locate in each loop
                    input_el = None
                    for sel in input_selectors:
                        try:
                            el = self.driver.find_element(By.CSS_SELECTOR, sel)
                            if el.is_displayed():
                                input_el = el
                                break
                        except Exception:
                            continue

                    # Fallback to hidden select using JS Dispatcher
                    if not input_el:
                        try:
                            native_select = self.driver.find_element(By.ID, "quantity")
                            if native_select:
                                logger.info(f"Selecting Qty {qty} via native dropdown fallback...")
                                self.driver.execute_script(
                                    "arguments[0].value = arguments[1]; arguments[0].dispatchEvent(new Event('change'));",
                                    native_select, str(qty)
                                )
                                time.sleep(2.5)
                                price = self.get_active_price(price_selectors)
                                seller = self.get_seller_name()
                                if price > 0:
                                    observations.append({
                                        "qty": qty, "price": price, "seller": seller
                                    })
                                    if price == current_tier["price"] and seller == current_tier["seller"]:
                                        current_tier["end_qty"] = qty
                                    else:
                                        current_tier = {
                                            "start_qty": qty,
                                            "end_qty": qty,
                                            "price": price,
                                            "seller": seller
                                        }
                                        all_ranges.append(current_tier)
                                        logger.info(f"Price Change (Fallback): Qty {qty} = ${price:.2f} by '{seller}'")
                                        if len(all_ranges) - 1 >= 5:
                                            logger.info(f"Reached 5 price changes (Fallback) at Qty {qty}; stopping quantity check early.")
                                            break
                                continue
                        except Exception:
                            pass
                        logger.warning("No quantity selector element found. Aborting loop.")
                        break

                    try:
                        logger.info(f"Typing Qty {qty} into text input...")
                        input_el.clear()
                        input_el.send_keys(Keys.CONTROL + "a")
                        input_el.send_keys(Keys.BACKSPACE)
                        input_el.send_keys(str(qty))
                        input_el.send_keys(Keys.ENTER)
                        time.sleep(2.5)

                        price = self.get_active_price(price_selectors)
                        seller = self.get_seller_name()

                        if price > 0:
                            observations.append({
                                "qty": qty, "price": price, "seller": seller
                            })
                            if price == current_tier["price"] and seller == current_tier["seller"]:
                                current_tier["end_qty"] = qty
                            else:
                                current_tier = {
                                    "start_qty": qty,
                                    "end_qty": qty,
                                    "price": price,
                                    "seller": seller
                                }
                                all_ranges.append(current_tier)
                                logger.info(f"Price Change Detected at Qty {qty}: ${price:.2f} by '{seller}'")
                                if len(all_ranges) - 1 >= 5:
                                    logger.info(f"Reached 5 price changes at Qty {qty}; stopping quantity check early.")
                                    break
                    except Exception as loop_err:
                        logger.warning(f"Error checking Qty {qty}: {loop_err}")

                # Restore input quantity to 1
                try:
                    input_el = None
                    for sel in input_selectors:
                        try:
                            el = self.driver.find_element(By.CSS_SELECTOR, sel)
                            if el.is_displayed():
                                input_el = el
                                break
                        except Exception:
                            continue
                    if input_el:
                        input_el.clear()
                        input_el.send_keys(Keys.CONTROL + "a")
                        input_el.send_keys(Keys.BACKSPACE)
                        input_el.send_keys("1")
                        input_el.send_keys(Keys.ENTER)
                        time.sleep(1.0)
                except Exception:
                    pass

            # ----------------------------------------------------
            # COMMON B2B RANGE FORMATTING (AJ:BB)
            # ----------------------------------------------------
            b2b_tiers = []
            for idx, r in enumerate(all_ranges):
                if r["start_qty"] > 1:
                    # Format range description
                    if r["start_qty"] == r["end_qty"]:
                        desc = f"QTY {r['start_qty']} | ${r['price']:.2f} | {r['seller']}"
                    else:
                        if (
                            idx == len(all_ranges) - 1
                            and observations[-1]["qty"] == max_quantity
                        ):
                            desc = f"QTY {r['start_qty']}++ | ${r['price']:.2f} | {r['seller']}"
                        else:
                            desc = f"QTY {r['start_qty']}-{r['end_qty']} | ${r['price']:.2f} | {r['seller']}"
                        
                    b2b_tiers.append({
                        "qty": r["start_qty"],
                        "price": r["price"],
                        "desc": desc
                    })

            # Limit to exactly 5 B2B tiers
            result["b2b_tiers"] = b2b_tiers[:5]
            result["observations"] = observations
            result["scan_complete"] = bool(
                observations and observations[-1]["qty"] == max_quantity
            )
            logger.info(f"Successfully scraped B2B Tiers: {result['b2b_tiers']}")

        except Exception as e:
            logger.error(f"Error scraping ASIN {asin}: {e}")
            result["status"] = "FAILED"
            result["error_msg"] = str(e)
            result["screenshot_path"] = self.capture_error_screenshot(asin, "scrape_error")

        return result

    def capture_error_screenshot(self, asin: str, error_type: str) -> str:
        """Captures a screenshot of the browser on failure and saves it to logs/errors."""
        try:
            os.makedirs("logs/errors", exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"logs/errors/{asin}_{error_type}_{ts}.png"
            self.driver.save_screenshot(filename)
            logger.info(f"Saved error screenshot to: {filename}")
            return os.path.abspath(filename)
        except Exception as e:
            logger.error(f"Failed to capture screenshot: {e}")
            return ""
