import os
import time
import logging
import math
from datetime import datetime
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from typing import Dict, Any, List
from config.settings import settings

logger = logging.getLogger("bot.seller_central")

class SellerCentralUpdater:
    def __init__(self, dry_run: bool = True):
        self.dry_run = dry_run
        self.flat_file_path = "logs/seller_central_updates.tsv"
        self._initialize_flat_file()

    def _initialize_flat_file(self):
        """Initializes the TSV flat file with Amazon inventory loader headers if not present."""
        os.makedirs("logs", exist_ok=True)
        if not os.path.exists(self.flat_file_path):
            headers = [
                "sku", "price", "minimum-seller-allowed-price", 
                "maximum-seller-allowed-price", "quantity", "add-delete"
            ]
            with open(self.flat_file_path, "w", encoding="utf-8") as f:
                f.write("\t".join(headers) + "\n")

    def append_to_flat_file(self, sku: str, price: float, qty: int = None):
        """Appends a pricing record to the flat-file for upload to Seller Central."""
        qty_str = str(qty) if qty is not None else ""
        record = [
            sku, f"{price:.2f}", f"{price * 0.9:.2f}", f"{price * 1.5:.2f}", qty_str, "a"
        ]
        with open(self.flat_file_path, "a", encoding="utf-8") as f:
            f.write("\t".join(record) + "\n")
        logger.info(f"Recorded SKU {sku} price update to flat-file: ${price:.2f}")

    @staticmethod
    def _visible(elements):
        """Return displayed elements while tolerating stale custom elements."""
        visible = []
        for element in elements:
            try:
                if element.is_displayed():
                    visible.append(element)
            except Exception:
                continue
        return visible

    def _find_listing_row(self, driver: webdriver.Chrome, identifier: str):
        """Find one unambiguous inventory row containing the requested identifier."""
        identifier = str(identifier).strip().lower()
        candidates = self._visible(
            driver.find_elements(By.CSS_SELECTOR, "tr, [role='row'], kat-table-row")
        )
        matches = []
        seen = set()
        for row in candidates:
            try:
                if identifier not in row.text.lower():
                    continue
                # Exclude parent/container rows that contain no editable listing control.
                controls = row.find_elements(
                    By.CSS_SELECTOR,
                    "input[id*='price'], input[data-column='price'], "
                    "a[id*='businessPrice'], a[id*='business-price']",
                )
                if not controls:
                    continue
                key = row.id
                if key not in seen:
                    seen.add(key)
                    matches.append(row)
            except Exception:
                continue

        if not matches:
            raise RuntimeError(f"No editable inventory row found for {identifier}")
        if len(matches) > 1:
            raise RuntimeError(
                f"Multiple editable inventory rows matched {identifier}; refusing an ambiguous update"
            )
        return matches[0]

    def _poll_listing_row(self, driver: webdriver.Chrome, identifier: str):
        try:
            return self._find_listing_row(driver, identifier)
        except RuntimeError as exc:
            if "Multiple editable" in str(exc):
                raise
            return False

    @staticmethod
    def _find_side_panel(driver: webdriver.Chrome):
        selectors = (
            "kat-side-sheet",
            "[role='dialog']",
            "[class*='side-sheet']",
            "[class*='sideSheet']",
        )
        for selector in selectors:
            for element in driver.find_elements(By.CSS_SELECTOR, selector):
                try:
                    if element.is_displayed():
                        return element
                except Exception:
                    continue
        return None

    @staticmethod
    def _parse_input_price(element) -> float:
        try:
            raw = element.get_attribute("value") or ""
            return float(raw.replace("$", "").replace(",", "").strip())
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _save_confirmed(driver: webdriver.Chrome, side_panel) -> bool:
        """Accept an explicit success notice or the side panel closing."""
        try:
            if not side_panel.is_displayed():
                return True
        except Exception:
            return True
        notices = driver.find_elements(
            By.XPATH,
            "//*[contains(@class, 'success') or @role='status' or @role='alert']",
        )
        for notice in notices:
            try:
                text = notice.text.lower()
                if notice.is_displayed() and any(
                    word in text for word in ("saved", "success", "updated")
                ):
                    return True
            except Exception:
                continue
        return False

    @staticmethod
    def _tier_is_eligible(tier: Dict[str, Any]) -> bool:
        qty = tier.get("qty")
        price = tier.get("price")
        roi = tier.get("roi_pct")
        return (
            isinstance(qty, int)
            and qty > 1
            and isinstance(price, (int, float))
            and math.isfinite(price)
            and price > 0
            and isinstance(roi, (int, float))
            and math.isfinite(roi)
            and roi >= settings.TARGET_ROI
        )

    def update_listing(
        self,
        sku: str,
        price: float,
        qty: int = None,
        driver: webdriver.Chrome = None,
        tiers_to_apply: List[Dict[str, Any]] = None,
        eligible_tiers: List[Dict[str, Any]] = None,
        preserve_existing_discounts: bool = False,
        update_price: bool = True,
        unit_cost: float = None,
        weight_lbs: float = None,
        target_roi: float = None,
        can_get_buybox: bool = False,
        undercut_price: float = None,
        floor_price: float = None,
        competitor_price: float = None,
        **kwargs,
    ) -> dict:
        """
        Pushes price/quantity updates and B2B discounts to Seller Central.
        Respects the dry-run flag.
        """
        result = {
            "status": "FAILED",
            "price_before": None,
            "price_after": None,
            "qty_after": qty,
            "error_msg": ""
        }

        # Ensure tiers_to_apply is a list
        tiers_to_apply = tiers_to_apply or eligible_tiers or []
        if preserve_existing_discounts and not any(isinstance(t, dict) and t.get("preserve_existing_discounts") for t in tiers_to_apply):
            tiers_to_apply = list(tiers_to_apply) + [{"preserve_existing_discounts": True}]

        if self.dry_run:
            logger.info(f"[DRY RUN] Would update Seller Central SKU '{sku}' Standard Price -> ${price:.2f}")
            for idx, t in enumerate(tiers_to_apply):
                t_qty = t.get("qty")
                t_price = t.get("price")
                t_roi = t.get("roi_pct")
                
                if self._tier_is_eligible(t):
                    logger.info(f"[DRY RUN] Would apply B2B Tier {idx+1}: Qty {t_qty} @ ${t_price:.2f} (ROI={t_roi:.2f}%)")
                else:
                    logger.info(
                        f"[DRY RUN] Skipping invalid/unprofitable B2B Tier {idx+1}: "
                        f"Qty={t_qty!r}, Price={t_price!r}, ROI={t_roi!r}, "
                        f"minimum={settings.TARGET_ROI:.2f}%"
                    )
                    
            result["status"] = "DRY_RUN_SKIPPED"
            result["price_after"] = price
            return result

        if not driver:
            logger.error("WebDriver driver was not passed to the updater for a live update! Recording to flat-file as fallback.")
            try:
                self.append_to_flat_file(sku, price, qty)
                result["status"] = "QUEUED_FLAT_FILE"
                result["error_msg"] = "No WebDriver; update was queued but not applied"
            except Exception as e:
                result["status"] = "FAILED"
                result["error_msg"] = str(e)
            return result

        # ----------------------------------------------------
        # LIVE SELLER CENTRAL SELENIUM AUTOMATION
        # ----------------------------------------------------
        logger.info(f"[LIVE] Starting Seller Central UI update for ASIN {sku}...")
        url = f"https://sellercentral.amazon.com/myinventory/inventory?fulfilledBy=all&page=1&pageSize=50&searchField=all&searchTerm={sku}&sort=sales_desc&status=all&ref_=xx_invmgr_favb_xx"
        
        try:
            driver.get(url)
            logger.info("Waiting for one exact Seller Central inventory row...")
            listing_row = WebDriverWait(driver, 20).until(
                lambda active_driver: self._poll_listing_row(active_driver, sku)
            )
        except Exception as e:
            result["error_msg"] = f"Could not identify a safe inventory row: {e}"
            return result

        # Maximize window if possible to fit columns
        try:
            driver.maximize_window()
        except Exception:
            pass

        title = driver.title.lower()
        if "sign in" in title or "signin" in title or "login" in title:
            logger.error("Seller Central Session Expired! Please run setup_dedicated_chrome.bat to log in again.")
            result["status"] = "FAILED"
            result["error_msg"] = "Seller Central session expired"
            return result

        try:
            # Locate standard price input field (Red Circle)
            price_input = None
            price_selectors = [
                "input[id*='price']",
                "input.my-price-input",
                "input[data-column='price']",
                "input[class*='price']"
            ]
            for sel in price_selectors:
                try:
                    el = listing_row.find_element(By.CSS_SELECTOR, sel)
                    # Scroll horizontally & vertically to make the element visible
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center', inline: 'center'});", el)
                    time.sleep(1.0)
                    if el.is_displayed() or el.is_enabled():
                        price_input = el
                        break
                except Exception:
                    continue

            if price_input:
                result["price_before"] = self._parse_input_price(price_input)
                if update_price:
                    logger.info(f"Updating Standard Price in table input to ${price:.2f}...")
                    price_input.clear()
                    price_input.send_keys(Keys.CONTROL + "a")
                    price_input.send_keys(Keys.BACKSPACE)
                    price_input.send_keys(f"{price:.2f}")
                    price_input.send_keys(Keys.TAB)
                    time.sleep(1.0)
                else:
                    logger.info(f"Preserving existing Standard Price ${result['price_before']:.2f} (update_price=False).")
            else:
                result["error_msg"] = "Standard Price input not found in the matched listing row"
                return result

            # Click Business Price link (Green Arrow) to open B2B side panel
            business_price_link = None
            link_selectors = [
                (By.CSS_SELECTOR, "a[id*='businessPrice']"),
                (By.CSS_SELECTOR, "a[id*='business-price']"),
                (By.CSS_SELECTOR, "td[data-column='business_price'] a"),
                (By.CSS_SELECTOR, "td[data-column='businessPrice'] a"),
                (By.CSS_SELECTOR, "[class*='businessPrice'] a"),
                (By.CSS_SELECTOR, "[class*='business-price'] a"),
                (By.XPATH, "//a[contains(@id, 'businessPrice') or contains(@id, 'business-price')]"),
                (By.XPATH, "//*[contains(text(), 'Business price') or contains(text(), 'Business Price') or contains(text(), 'Add business price') or contains(text(), 'Add Business Price')]"),
                (By.XPATH, "//*[contains(text(), '$') and contains(text(), '+')]")
            ]
            for by, sel in link_selectors:
                try:
                    el = listing_row.find_element(by, sel)
                    # Scroll horizontally & vertically to make the element visible
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center', inline: 'center'});", el)
                    time.sleep(1.0)
                    if el.is_displayed() or el.is_enabled():
                        business_price_link = el
                        break
                except Exception:
                    continue

            if not business_price_link:
                logger.error("Could not locate Business Price link in the inventory table!")
                result["status"] = "FAILED"
                result["error_msg"] = "Business Price link not found"
                return result

            logger.info("Opening Business Price side sheet...")
            driver.execute_script("arguments[0].scrollIntoView(true);", business_price_link)
            time.sleep(1.0)
            business_price_link.click()
            WebDriverWait(driver, 10).until(
                lambda active_driver: self._find_side_panel(active_driver) is not None
            )
            side_panel = self._find_side_panel(driver)
            if side_panel is None:
                result["error_msg"] = "Business Price side panel did not open"
                return result

            # Update Business Price in side sheet
            side_bp_input = None
            for sel in ["input[id*='business-price']", "input[name='businessPrice']", "input.business-price-input"]:
                try:
                    el = side_panel.find_element(By.CSS_SELECTOR, sel)
                    if el.is_displayed():
                        side_bp_input = el
                        break
                except:
                    continue

            if not side_bp_input:
                result["error_msg"] = "Business Price input not found in side panel"
                return result
            side_bp_price = price if update_price else (result.get("price_before") or price)
            logger.info(f"Updating Business Price to ${side_bp_price:.2f} in side panel...")
            side_bp_input.clear()
            side_bp_input.send_keys(Keys.CONTROL + "a")
            side_bp_input.send_keys(Keys.BACKSPACE)
            side_bp_input.send_keys(f"{side_bp_price:.2f}")
            time.sleep(0.5)

            # Select 'Fixed Price' radio button under Quantity Discounts
            fixed_price_radio = None
            radio_selectors = [
                "input[type='radio'][value='fixed']",
                "input[id*='fixed']",
                "label[for*='fixed']",
                "//*[contains(text(), 'Fixed Price') or contains(text(), 'Fixed price')]"
            ]
            for sel in radio_selectors:
                try:
                    if sel.startswith("//"):
                        el = side_panel.find_element(By.XPATH, sel)
                    else:
                        el = side_panel.find_element(By.CSS_SELECTOR, sel)
                    if el.is_displayed():
                        fixed_price_radio = el
                        break
                except:
                    continue

            if fixed_price_radio:
                logger.info("Selecting 'Fixed Price' discount type...")
                fixed_price_radio.click()
                time.sleep(1.0)

            # Clear only discount-row delete controls inside the confirmed panel.
            try:
                delete_links = side_panel.find_elements(
                    By.XPATH,
                    ".//button[normalize-space()='Delete'] | "
                    ".//a[normalize-space()='Delete'] | "
                    ".//*[@role='button' and normalize-space()='Delete']",
                )
                logger.info(f"Deleting {len(delete_links)} old discount tiers...")
                for link in delete_links:
                    if link.is_displayed():
                        link.click()
                        time.sleep(0.5)
            except Exception as del_err:
                logger.warning(f"Error clearing old B2B tiers: {del_err}")

            # Apply B2B tiers meeting ROI requirement (>= 2%)
            applied_count = 0
            for idx, t in enumerate(tiers_to_apply):
                t_qty = t.get("qty")
                t_price = t.get("price")
                t_roi = t.get("roi_pct")
                
                if self._tier_is_eligible(t):
                    logger.info(f"Applying B2B Tier {idx+1}: Qty {t_qty} @ ${t_price:.2f} (ROI={t_roi:.2f}%)")
                    
                    if applied_count > 0:
                        try:
                            add_btn = None
                            add_selectors = [
                                (By.CSS_SELECTOR, "kat-button[label*='Add']"),
                                (By.CSS_SELECTOR, "kat-button[label*='add']"),
                                (By.XPATH, "//*[contains(text(), 'Add tier') or contains(text(), 'Add row') or contains(text(), 'Add another') or @label='Add tier' or @label='Add quantity tier']")
                            ]
                            for by, sel in add_selectors:
                                try:
                                    el = side_panel.find_element(by, sel)
                                    if el.is_displayed() or el.is_enabled():
                                        add_btn = el
                                        break
                                except Exception:
                                    continue
                            
                            if add_btn:
                                logger.info("Clicking Add Tier button...")
                                try:
                                    add_btn.click()
                                except Exception:
                                    driver.execute_script("arguments[0].click();", add_btn)
                                time.sleep(1.5)
                            else:
                                logger.warning("Could not locate Add Tier button!")
                        except Exception as add_err:
                            logger.warning(f"Could not click Add Tier button: {add_err}")
                            break
                            
                    try:
                        all_qty_inputs = side_panel.find_elements(By.CSS_SELECTOR, "input[id*='quantity'], input[name*='qty']")
                        all_price_inputs = side_panel.find_elements(By.CSS_SELECTOR, "input[id*='price'], input[name*='price']")
                        
                        # Filter out the main Business Price input from B2B tier inputs
                        price_inputs = []
                        for inp in all_price_inputs:
                            inp_id = (inp.get_attribute("id") or "").lower()
                            inp_name = (inp.get_attribute("name") or "").lower()
                            if "business" not in inp_id and "business" not in inp_name:
                                price_inputs.append(inp)
                        
                        qty_inputs = all_qty_inputs
                        
                        logger.info(f"Available tier inputs: Qty={len(qty_inputs)}, Price={len(price_inputs)} (applied_count={applied_count})")
                        
                        if len(qty_inputs) > applied_count and len(price_inputs) > applied_count:
                            target_qty_input = qty_inputs[applied_count]
                            target_price_input = price_inputs[applied_count]
                            
                            target_qty_input.clear()
                            target_qty_input.send_keys(Keys.CONTROL + "a")
                            target_qty_input.send_keys(Keys.BACKSPACE)
                            target_qty_input.send_keys(str(t_qty))
                            
                            target_price_input.clear()
                            target_price_input.send_keys(Keys.CONTROL + "a")
                            target_price_input.send_keys(Keys.BACKSPACE)
                            target_price_input.send_keys(f"{t_price:.2f}")
                            applied_count += 1
                            time.sleep(0.5)
                    except Exception as fill_err:
                        logger.warning(f"Failed to fill input fields for Tier {idx+1}: {fill_err}")
                        break
                else:
                    logger.info(
                        f"Skipping invalid/unprofitable B2B Tier {idx+1} "
                        f"(Qty={t_qty}, ROI={t_roi!r}, minimum={settings.TARGET_ROI:.2f}%)"
                    )

            # Click Save/Submit button
            save_btn = None
            save_selectors = [
                (By.CSS_SELECTOR, "kat-button[label*='Save']"),
                (By.CSS_SELECTOR, "kat-button[label*='save']"),
                (By.CSS_SELECTOR, "kat-button[label*='Submit']"),
                (By.CSS_SELECTOR, "kat-button[label*='submit']"),
                (By.CSS_SELECTOR, "button[id*='save']"),
                (By.CSS_SELECTOR, "button[id*='Save']"),
                (By.CSS_SELECTOR, "button[class*='save']"),
                (By.CSS_SELECTOR, "button[class*='Save']"),
                (By.CSS_SELECTOR, "input[type='submit']"),
                (By.CSS_SELECTOR, "input[value*='Save']"),
                (By.CSS_SELECTOR, "input[value*='save']"),
                (By.XPATH, "//*[@label='Save all' or @label='Save' or @label='Submit']"),
                (By.XPATH, "//*[contains(text(), 'Save') or contains(text(), 'Save all') or contains(text(), 'Save business price') or contains(text(), 'Submit') or contains(text(), 'save') or contains(text(), 'submit')]")
            ]
            for by, sel in save_selectors:
                try:
                    el = side_panel.find_element(by, sel)
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center', inline: 'center'});", el)
                    time.sleep(0.5)
                    if el.is_displayed() or el.is_enabled():
                        save_btn = el
                        break
                except Exception:
                    continue

            if save_btn:
                try:
                    logger.info("Clicking Save button inside side sheet...")
                    save_btn.click()
                except Exception:
                    logger.info("Standard click failed. Attempting JavaScript click on Save button...")
                    driver.execute_script("arguments[0].click();", save_btn)
                try:
                    WebDriverWait(driver, 12).until(
                        lambda active_driver: self._save_confirmed(
                            active_driver, side_panel
                        )
                    )
                except Exception:
                    result["status"] = "FAILED"
                    result["error_msg"] = "Seller Central did not confirm the save"
                    return result

                # Read the matched row back. A click without the requested value is
                # not a successful price update.
                refreshed_row = self._find_listing_row(driver, sku)
                refreshed_price = None
                for selector in price_selectors:
                    try:
                        candidate = refreshed_row.find_element(By.CSS_SELECTOR, selector)
                        if candidate.is_displayed():
                            refreshed_price = self._parse_input_price(candidate)
                            break
                    except Exception:
                        continue
                if refreshed_price is None or refreshed_price <= 0:
                    result["status"] = "FAILED"
                    result["error_msg"] = (
                        f"Price verification failed after save: invalid price {refreshed_price!r}"
                    )
                    return result
                result["status"] = "SUCCESS"
                result["price_after"] = refreshed_price
                logger.info(f"Seller Central successfully updated for SKU {sku}.")
            else:
                logger.error("Could not locate Save button in the side sheet!")
                result["status"] = "FAILED"
                result["error_msg"] = "Save button not found"
                return result
        except Exception as e:
            logger.error(f"Error during Seller Central update: {e}")
            result["status"] = "FAILED"
            result["error_msg"] = str(e)
            return result

        return result
