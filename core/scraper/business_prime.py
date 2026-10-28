import os
import time
import logging
import re
from datetime import datetime
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from core.scraper.parsers import clean_price, parse_base_price
from typing import Dict, Any, List, Optional

logger = logging.getLogger("bot.scraper")


def clean_seller_name(val: str) -> str:
    """Cleans seller name by removing parenthetical ratings, sold by prefixes, and extra whitespace."""
    if not val:
        return "Amazon"
    text = re.sub(r"\s+", " ", str(val)).strip()
    text = re.sub(r"^(?:ships from and )?sold by[:\s]+", "", text, flags=re.I)
    text = re.sub(r"^seller[:\s]+", "", text, flags=re.I)
    text = re.sub(r"\s+(?:and )?fulfilled by.*$", "", text, flags=re.I)
    text = re.sub(r"\s+seller credentials:.*$", "", text, flags=re.I)
    text = re.sub(r"\s+(?:Returns|Return policy|Payment|Secure transaction|Ships from|Customer service|Details|Packaging).*$", "", text, flags=re.I)
    if "(" in text:
        text = text.split("(")[0].strip()
    # Strip trailing rating text if parenthesized split wasn't applicable
    text = re.sub(r"\s+\d+[\d,]*\s+ratings?.*$", "", text, flags=re.I)
    text = re.sub(r"\s+\d+%.*$", "", text, flags=re.I)
    return text.strip().strip(".:;,")


def money_to_float(value: str):
    if not value:
        return None
    match = re.search(r"([0-9][0-9,]*(?:\.[0-9]{2})?)", str(value))
    return float(match.group(1).replace(",", "")) if match else None


def is_captcha_or_block(page_text: str) -> bool:
    text = (page_text or "").lower()
    checks = [
        "enter the characters you see below",
        "sorry, we just need to make sure you're not a robot",
        "type the characters",
        "captcha",
        "robot check",
        "automated access",
    ]
    return any(item in text for item in checks)


BUYBOX_QUANTITY_HELPERS = r"""
() => {
  const norm = (value) => (value || '').replace(/\s+/g, ' ').trim();

  const rectFor = (el) => {
    let current = el;
    for (let i = 0; current && i < 5; i += 1) {
      const rect = current.getBoundingClientRect();
      if (rect.width > 0 || rect.height > 0) {
        return rect;
      }
      current = current.parentElement;
    }
    return el.getBoundingClientRect();
  };

  const visibleEnough = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    const rect = rectFor(el);
    return rect.width > 0 || rect.height > 0;
  };

  const addButton = () => (
    document.querySelector('#add-to-cart-button') ||
    document.querySelector('#add-to-cart-button-ubb') ||
    document.querySelector('input[name="submit.add-to-cart"]') ||
    document.querySelector('[data-action="add-to-cart"]')
  );

  const overlapX = (a, b) => Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));

  const optionForQty = (select, qty) => {
    if (!select) return null;
    const target = String(qty);
    return Array.from(select.options || []).find((opt) => {
      const text = norm(opt.textContent);
      return !opt.disabled && (opt.value === target || text === target);
    }) || null;
  };

  const selectedQty = (select) => {
    if (!select) return null;
    const raw = norm(
      (select.selectedOptions && select.selectedOptions[0] && select.selectedOptions[0].textContent) ||
      select.value ||
      ''
    );
    const match = raw.match(/^\s*(\d+)\s*$/);
    return match ? Number(match[1]) : null;
  };

  const scoreSelect = (select, qty) => {
    let score = 0;
    if (qty && optionForQty(select, qty)) score += 400;
    if (select.id === 'quantity') score += 80;
    if ((select.getAttribute('name') || '').toLowerCase() === 'quantity') score += 80;

    const root = select.closest('#desktop_buybox, #buybox, #rightCol, #newAccordionRow');
    if (root) score += 500;

    const add = addButton();
    if (add) {
      const addRect = rectFor(add);
      const rect = rectFor(select);
      const verticalDistance = Math.abs(((rect.top + rect.bottom) / 2) - addRect.top);
      score += Math.max(0, 350 - verticalDistance);
      if (rect.top < addRect.top && rect.bottom > addRect.top - 240) score += 260;
      if (overlapX(rect, addRect) > 20) score += 180;
    }

    const containerText = norm(
      (select.closest('.a-row, .a-section, .a-spacing-base, .a-box, div') || select).innerText ||
      (select.closest('.a-row, .a-section, .a-spacing-base, .a-box, div') || select).textContent ||
      ''
    );
    if (/\b(?:quantity|qty)\b/i.test(containerText) && !/\btotal\s+qty\b/i.test(containerText)) {
      score += 80;
    }
    if (/\btotal\s+qty\b/i.test(containerText) && !/\bquantity\s*:/i.test(containerText)) {
      score -= 250;
    }
    if (!visibleEnough(select)) score -= 20;
    return score;
  };

  const quantitySelects = () => {
    const selectors = [
      'select#quantity',
      'select[name="quantity"]',
      'select[aria-label*="quantity" i]',
      'select[id*="quantity" i]',
      'select[name*="quantity" i]'
    ];
    return Array.from(document.querySelectorAll(selectors.join(',')))
      .filter((select, index, all) => all.indexOf(select) === index)
      .filter((select) => (select.options || []).length > 0);
  };

  const pickSelect = (qty) => {
    const candidates = quantitySelects()
      .map((select) => ({ select, score: scoreSelect(select, qty) }))
      .filter((item) => !qty || optionForQty(item.select, qty));
    if (!candidates.length) return null;
    candidates.sort((a, b) => b.score - a.score);
    return candidates[0].select;
  };

  const describeSelect = (select) => {
    if (!select) return '';
    const rect = rectFor(select);
    return norm([
      select.id ? `id=${select.id}` : '',
      select.name ? `name=${select.name}` : '',
      `selected=${selectedQty(select) || ''}`,
      `x=${Math.round(rect.left)}`,
      `y=${Math.round(rect.top)}`
    ].filter(Boolean).join(' '));
  };

  const optionsText = (select) => (
    Array.from((select && select.options) || [])
      .map((opt) => norm(opt.textContent || opt.value || ''))
      .filter(Boolean)
  );

  const visibleQuantityTextInput = () => {
    const add = addButton();
    const addRect = add ? rectFor(add) : null;
    const candidates = Array.from(document.querySelectorAll(
      'input.quantity-text-input-with-label, input[id*="quantityTextInput"], input[aria-label*="quantity" i]'
    ))
      .filter(visibleEnough)
      .map((input) => {
        const rect = rectFor(input);
        let score = 0;
        const container = input.closest('.quantity-picker, .quantity-input-box-container, #quantityRelocate_feature_div, #desktop_qualifiedBuyBox, #desktop_buybox, #buybox, #rightCol');
        if (container) score += 400;
        if ((input.id || '').includes('quantityTextInput')) score += 250;
        if ((input.className || '').includes('quantity-text-input')) score += 250;
        if (addRect) {
          const isAboveAddButton = rect.bottom <= addRect.top + 20;
          const closeToAddButton = rect.top >= addRect.top - 260;
          const horizontallyRelated = overlapX(rect, addRect) > 20 || rect.left <= addRect.right;
          if (isAboveAddButton) score += 260;
          if (closeToAddButton) score += 220;
          if (horizontallyRelated) score += 160;
          score -= Math.abs(rect.bottom - addRect.top);
        }
        return { input, score };
      });
    candidates.sort((a, b) => b.score - a.score);
    return candidates.length ? candidates[0].input : null;
  };

  const visibleBuyBoxQty = () => {
    const input = visibleQuantityTextInput();
    if (input) {
      const match = String(input.value || '').match(/\d+/);
      if (match) {
        return { qty: Number(match[0]), text: `Quantity: ${match[0]}`, source: 'text-input' };
      }
    }

    const add = addButton();
    const addRect = add ? rectFor(add) : null;
    const nodes = Array.from(document.querySelectorAll('span, div, button, label, a'))
      .filter(visibleEnough)
      .map((el) => {
        const text = norm(el.innerText || el.textContent || '');
        return { el, text, rect: rectFor(el) };
      })
      .filter((item) => item.text && item.text.length <= 80)
      .filter((item) => !/\btotal\s+qty\b/i.test(item.text))
      .map((item) => {
        const match = item.text.match(/\b(?:quantity|qty)\s*:\s*(\d+)\b/i);
        return match ? { ...item, qty: Number(match[1]) } : null;
      })
      .filter(Boolean);

    const nearby = nodes.filter((item) => {
      if (!addRect) return true;
      const isAboveAddButton = item.rect.bottom <= addRect.top + 12;
      const closeToAddButton = item.rect.top >= addRect.top - 180;
      const horizontallyRelated = overlapX(item.rect, addRect) > 20 || item.rect.left <= addRect.right;
      return isAboveAddButton && closeToAddButton && horizontallyRelated;
    });
    const usable = nearby.length ? nearby : nodes;
    usable.sort((a, b) => {
      if (!addRect) return a.text.length - b.text.length;
      return Math.abs(a.rect.bottom - addRect.top) - Math.abs(b.rect.bottom - addRect.top);
    });
    const picked = usable[0];
    return picked ? { qty: picked.qty, text: picked.text } : { qty: null, text: '' };
  };

  const clickableForQuantityText = (el) => {
    let current = el;
    for (let i = 0; current && i < 7; i += 1) {
      const button = current.matches && current.matches('button, a, [role="button"], .a-button, .a-button-dropdown')
        ? current
        : current.querySelector && current.querySelector('button, a, [role="button"], .a-button, .a-button-dropdown');
      if (button && visibleEnough(button)) {
        return button;
      }
      if (current.matches && current.matches('.a-dropdown-container, [data-action], [aria-haspopup="listbox"], [aria-haspopup="menu"]')) {
        return current;
      }
      current = current.parentElement;
    }
    return el;
  };

  const visibleBuyBoxQtyTrigger = () => {
    const add = addButton();
    const addRect = add ? rectFor(add) : null;
    const nodes = Array.from(document.querySelectorAll('span, div, button, label, a'))
      .filter(visibleEnough)
      .map((el) => {
        const text = norm(el.innerText || el.textContent || '');
        return { el, text, rect: rectFor(el) };
      })
      .filter((item) => /\b(?:quantity|qty)\s*:\s*\d+\b/i.test(item.text))
      .filter((item) => !/\btotal\s+qty\b/i.test(item.text));

    const scored = nodes.map((item) => {
      let score = 0;
      if (addRect) {
        const isAboveAddButton = item.rect.bottom <= addRect.top + 16;
        const closeToAddButton = item.rect.top >= addRect.top - 220;
        const horizontallyRelated = overlapX(item.rect, addRect) > 20 || item.rect.left <= addRect.right;
        if (isAboveAddButton) score += 300;
        if (closeToAddButton) score += 250;
        if (horizontallyRelated) score += 180;
        score -= Math.abs(item.rect.bottom - addRect.top);
      }
      score -= item.text.length;
      return { ...item, score };
    });

    scored.sort((a, b) => b.score - a.score);
    const picked = scored[0];
    return picked ? clickableForQuantityText(picked.el) : null;
  };

  const visibleQuantityOption = (qty) => {
    const target = String(qty);
    const roots = Array.from(document.querySelectorAll('.a-popover, [role="listbox"], [role="menu"], ul, ol, div'))
      .filter(visibleEnough)
      .filter((root) => {
        const text = norm(root.innerText || root.textContent || '');
        return text.split(' ').length <= 80 && new RegExp(`(^|\\s)${target}(\\s|$)`).test(text);
      });
    const searchRoots = roots.length ? roots : [document.body];
    const candidates = [];

    for (const root of searchRoots) {
      const nodes = Array.from(root.querySelectorAll('a.a-dropdown-link, li.a-dropdown-item a, [role="option"], [role="menuitem"], button, a, li, span'))
        .filter(visibleEnough)
        .map((el) => ({ el, text: norm(el.innerText || el.textContent || ''), rect: rectFor(el), root }))
        .filter((item) => item.text === target || item.text === `Qty: ${target}` || item.text === `Quantity: ${target}`);
      for (const item of nodes) {
        let score = 0;
        if (item.el.matches && item.el.matches('a.a-dropdown-link, li.a-dropdown-item a, [role="option"], [role="menuitem"], button, a')) score += 300;
        if (item.root.classList && item.root.classList.contains('a-popover')) score += 300;
        score -= item.text.length;
        candidates.push({ ...item, score });
      }
    }

    candidates.sort((a, b) => b.score - a.score);
    return candidates.length ? candidates[0].el : null;
  };

  window.__discountLadderQtyHelpers = {
    optionForQty,
    optionsText,
    pickSelect,
    selectedQty,
    describeSelect,
    visibleBuyBoxQty,
    visibleQuantityTextInput,
    visibleBuyBoxQtyTrigger,
    visibleQuantityOption
  };
}
"""


class BusinessPrimeScraper:
    def __init__(self, driver: webdriver.Chrome):
        self.driver = driver
        self.base_url = "https://www.amazon.com"
        self.use_sbo_mode: bool = False

    def ensure_helpers(self):
        try:
            self.driver.execute_script(
                f"""
                ({BUYBOX_QUANTITY_HELPERS})();
                try {{
                    window.open = function(url) {{
                        if (url) window.location.href = url;
                        return window;
                    }};
                    document.querySelectorAll("a[target='_blank'], a[target='_new']").forEach(a => {{
                        a.removeAttribute('target');
                        a.target = '_self';
                    }});
                }} catch (e) {{}}
                """
            )
        except Exception as e:
            logger.debug("Failed injecting buybox quantity helpers: %s", e)

    def ensure_valid_window(self) -> bool:
        """
        Ensures the driver is connected to an active, valid browser window.
        Closes any stray/extra tabs opened accidentally, and focuses on a valid tab.
        Prevents 'no such window: target window already closed' errors.
        """
        if not self.driver:
            return False
        try:
            handles = self.driver.window_handles
            if not handles:
                logger.warning("No window handles available in Chrome session. Creating fresh tab...")
                try:
                    self.driver.switch_to.new_window('tab')
                    handles = self.driver.window_handles
                except Exception as nw_err:
                    logger.error("Failed to create new window: %s", nw_err)
                    return False

            if not handles:
                return False

            primary = handles[0]
            if len(handles) > 1:
                logger.info("Detected %d open tabs in Business Prime. Closing extra tabs...", len(handles))
                for handle in handles[1:]:
                    try:
                        self.driver.switch_to.window(handle)
                        self.driver.close()
                    except Exception:
                        pass

            self.driver.switch_to.window(primary)
            _ = self.driver.current_url
            return True
        except Exception as e:
            logger.warning("Active window error (%s). Attempting window handle recovery...", e)
            try:
                handles = self.driver.window_handles
                if handles:
                    for h in handles:
                        try:
                            self.driver.switch_to.window(h)
                            _ = self.driver.current_url
                            logger.info("Successfully recovered to window handle %s.", h)
                            return True
                        except Exception:
                            continue
                try:
                    self.driver.switch_to.new_window('tab')
                    _ = self.driver.current_url
                    logger.info("Opened and switched to fresh tab.")
                    return True
                except Exception:
                    pass
            except Exception as rec_err:
                logger.error("Failed to recover window handle: %s", rec_err)
            return False

    def is_buybox_suppressed(self) -> bool:
        """
        Returns True if the Buy Box is suppressed (e.g. no Add to Cart button,
        only 'See All Buying Options' is displayed).
        """
        try:
            add_to_cart = self.driver.find_elements(
                By.CSS_SELECTOR, "#add-to-cart-button, input[name=\'submit.add-to-cart\'], #buy-now-button"
            )
            if any(btn.is_displayed() for btn in add_to_cart):
                return False

            suppressed_indicators = [
                "#buybox-seeAllBuyingOffer",
                "#buybox-seeAllBuyingOffer-announce",
                "#all-buying-options-announce",
                "#all-buying-options",
                "input[name=\'submit.see-all-buying-choices\']",
                "#unqualifiedBuyBox_feature_div",
            ]
            for sel in suppressed_indicators:
                elems = self.driver.find_elements(By.CSS_SELECTOR, sel)
                if any(el.is_displayed() for el in elems):
                    return True

            buybox_areas = self.driver.find_elements(
                By.CSS_SELECTOR, "#desktop_buybox, #buybox, #unqualifiedBuyBox_feature_div"
            )
            for area in buybox_areas:
                text = (area.text or "").lower()
                if "see all buying option" in text or "all buying option" in text or "buying choices" in text:
                    return True
        except Exception:
            pass
        return False

    def navigate_to_asin(self, asin: str, link: str = "") -> bool:
        """Navigate to the Amazon detail page without adding currency parameters."""
        asin = str(asin).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{10}", asin):
            logger.error(f"Invalid ASIN format: {asin!r}")
            return False
        url = link if link else f"{self.base_url}/dp/{asin}?th=1"
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").lower()
        if parsed.scheme not in ("http", "https") or not (
            hostname == "amazon.com" or hostname.endswith(".amazon.com")
        ):
            logger.error(f"Refusing non-Amazon product URL for ASIN {asin}")
            return False
        
        logger.info(f"Navigating to detail URL: {url}")
        self.ensure_valid_window()
        try:
            self.driver.get(url)
            WebDriverWait(self.driver, 15).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            self.ensure_helpers()
            return True
        except Exception as e:
            logger.warning(f"Navigation to {url} failed ({e}). Attempting window recovery and retry...")
            try:
                if self.ensure_valid_window():
                    self.driver.get(url)
                    WebDriverWait(self.driver, 15).until(
                        EC.presence_of_element_located((By.TAG_NAME, "body"))
                    )
                    self.ensure_helpers()
                    return True
            except Exception as retry_err:
                logger.error(f"Navigation retry failed for {url}: {retry_err}")
            return False

    def set_us_zip_code(self, zip_code: str = "77713") -> bool:
        """Sets the Amazon delivery location zip code to ensure US domestic pricing."""
        if getattr(self, "_location_verified", False):
            return True
        try:
            try:
                location_el = WebDriverWait(self.driver, 2).until(
                    EC.presence_of_element_located((By.ID, "glow-ingress-line2"))
                )
                location_text = location_el.text
                if zip_code in location_text or "77713" in location_text or "Beaumont" in location_text:
                    logger.info(f"Amazon delivery location is already correct: {location_text}")
                    self._location_verified = True
                    return True
            except Exception:
                location_text = ""

            try:
                slot_el = self.driver.find_element(By.CSS_SELECTOR, "#nav-global-location-slot, #glow-ingress-block, #contextualIngressPtLabel_deliveryShortLine")
                slot_text = slot_el.text
                if zip_code in slot_text or "77713" in slot_text or "Beaumont" in slot_text:
                    logger.info(f"Amazon delivery location slot is already correct: {slot_text}")
                    self._location_verified = True
                    return True
            except Exception:
                pass

            logger.info(f"Amazon location currently '{location_text}'. Updating location to US Zip Code {zip_code}...")
            
            picker_selectors = [
                "#nav-global-location-popover-link",
                "#nav-global-location-slot",
                "#glow-ingress-block",
                "#contextualIngressPtLabel_deliveryShortLine",
                "[data-csa-c-slot-id='nav-global-location-slot']",
            ]
            picker = None
            for sel in picker_selectors:
                try:
                    el = self.driver.find_element(By.CSS_SELECTOR, sel)
                    if el.is_displayed():
                        picker = el
                        break
                except Exception:
                    continue
            
            if picker:
                picker.click()
                time.sleep(1.5)
            
            zip_input = WebDriverWait(self.driver, 5).until(
                EC.element_to_be_clickable((By.ID, "GLUXZipUpdateInput"))
            )
            zip_input.clear()
            zip_input.send_keys(zip_code)
            
            apply_btn = WebDriverWait(self.driver, 5).until(
                EC.element_to_be_clickable((By.ID, "GLUXZipUpdate"))
            )
            apply_btn.click()
            time.sleep(2.0)
            
            self.driver.refresh()
            time.sleep(2.0)
            
            try:
                location_text = self.driver.find_element(By.ID, "glow-ingress-line2").text
                logger.info(f"Successfully updated Amazon location: {location_text}")
            except Exception:
                pass
            return True
        except Exception as e:
            logger.warning(f"Could not automatically set US zip code: {e}")
            return False

    def check_auth_or_captcha(self) -> str:
        """
        Checks if the page is currently showing a captcha, login page, or error.
        Returns 'OK', 'CAPTCHA', 'LOGIN', or 'ERROR'.
        """
        title = (self.driver.title or "").lower()
        try:
            body_text = self.driver.find_element(By.TAG_NAME, "body").text.lower()
        except Exception:
            body_text = ""

        if is_captcha_or_block(body_text) or "captcha" in title or "robot check" in title:
            logger.warning("Amazon CAPTCHA detected!")
            return "CAPTCHA"

        if "sign in" in title or "signin" in title or "sign-in" in title or "enter your email" in body_text:
            logger.warning("Amazon Login prompt detected! Login session may have expired.")
            return "LOGIN"

        if "sorry! we couldn't find that page" in title or "page not found" in body_text:
            logger.warning("Product page not found (404).")
            return "NOT_FOUND"

        return "OK"

    def expand_see_more_in_offer(self, offer_element) -> bool:
        """If an AOD offer card has a collapsed 'See more' expander, click it to reveal seller details."""
        if not offer_element:
            return False
        try:
            # 1. Search for Amazon standard expander elements
            selectors = [
                ".a-expander-prompt",
                "[data-action='a-expander-toggle']",
                "a.a-expander-header",
                "[id*='see-more' i]",
                "[id*='show-more' i]",
                "[id*='expander' i]",
            ]
            for sel in selectors:
                try:
                    for el in offer_element.find_elements(By.CSS_SELECTOR, sel):
                        txt = (el.text or el.get_attribute("textContent") or "").strip().lower()
                        if "see more" in txt or "show more" in txt:
                            self.driver.execute_script(
                                "if (arguments[0].tagName === 'A') { arguments[0].removeAttribute('target'); arguments[0].target = '_self'; } arguments[0].scrollIntoView({block: 'nearest'}); arguments[0].click();",
                                el
                            )
                            time.sleep(0.4)
                            return True
                except Exception:
                    continue
        except Exception:
            pass

        # 2. JavaScript DOM walker search for any text node with 'see more'
        try:
            clicked = self.driver.execute_script(
                """
                const root = arguments[0];
                if (!root) return false;
                const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
                let node;
                while (node = walker.nextNode()) {
                  const text = (node.textContent || '').trim().toLowerCase();
                  if (text === 'see more' || text === 'v see more' || text.startsWith('see more')) {
                    const target = node.closest('a, button, [data-action], span') || node;
                    if (target.tagName === 'A') {
                        target.removeAttribute('target');
                        target.target = '_self';
                    }
                    target.click();
                    return true;
                  }
                }
                return false;
                """,
                offer_element,
            )
            if clicked:
                time.sleep(0.4)
                return True
        except Exception:
            pass
        return False

    def extract_offer_data(self) -> Dict[str, Any]:
        """Extracts offer price, seller, and selected quantity from active buybox."""
        self.ensure_helpers()
        data = self.driver.execute_script(
            """
            return (() => {
              const text = (sel) => {
                const el = document.querySelector(sel);
                return el ? (el.textContent || '').replace(/\\s+/g, ' ').trim() : null;
              };
              const priceRaw =
                text('#corePrice_feature_div .a-price .a-offscreen') ||
                text('#corePriceDisplay_desktop_feature_div .a-price .a-offscreen') ||
                text('.priceToPay .a-offscreen') ||
                text('.apex-pricetopay-value .a-offscreen') ||
                text('#price_inside_buybox') ||
                text('#newBuyBoxPrice') ||
                text('.a-price .a-offscreen') ||
                text('.a-color-price');
              const merchant =
                text('#merchant-info') ||
                text('[offer-display-feature-name="desktop-merchant-info"]') ||
                text('#tabular-buybox');
              const directSeller =
                text('#sellerProfileTriggerId') ||
                text('#merchant-info a[href*="seller"]') ||
                text('#merchant-info a[href*="/sp?"]') ||
                text('#merchant-info a') ||
                text('[tabular-attribute-name="Sold by"] a') ||
                text('[tabular-attribute-name="Sold by"] span');
              const quantityInput = document.querySelector('input.quantity-text-input-with-label, input[id*="quantityTextInput"], input[aria-label*="quantity" i]');
              const selectedQty = quantityInput ? quantityInput.value : (text('#quantity option:checked') || text('#quantity'));
              return {
                priceRaw,
                merchant,
                directSeller,
                selectedQty
              };
            })();
            """
        )
        if not data:
            return {"price": 0.0, "seller": "Amazon"}

        price_raw = str(data.get("priceRaw") or "")
        price_val = clean_price(price_raw)
        if price_val <= 0:
            price_val = money_to_float(price_raw) or 0.0

        seller = data.get("directSeller") or ""
        merchant = data.get("merchant") or ""
        if not seller and merchant:
            match = re.search(
                r"(?:sold\s+by|ships\s+from\s+and\s+sold\s+by)\s*:?[\s-]*(.+?)(?:\s+(?:and\s+)?(?:fulfilled\s+by|ships\s+from|seller\s+credentials|business\s+hour|return\s+policy|\.|\$))",
                merchant,
                flags=re.I,
            )
            seller = match.group(1) if match else merchant

        return {
            "price": price_val,
            "seller": clean_seller_name(seller),
            "selected_qty": data.get("selectedQty")
        }

    def change_quantity(self, qty: int) -> bool:
        """Changes the quantity in the Buy Box using text input, popover dropdown, or select element."""
        self.ensure_helpers()
        # Strategy 1: Direct text input typing
        try:
            typed = self.driver.execute_script(
                """
                const qty = arguments[0];
                const input = window.__discountLadderQtyHelpers ? window.__discountLadderQtyHelpers.visibleQuantityTextInput() : null;
                if (!input) return false;
                input.value = String(qty);
                input.setAttribute('value', String(qty));
                input.dispatchEvent(new Event('input', { bubbles: true }));
                input.dispatchEvent(new Event('change', { bubbles: true }));
                const hidden = document.querySelector('input[name="items[0.base][quantity]"]');
                if (hidden) {
                  hidden.value = String(qty);
                  hidden.setAttribute('value', String(qty));
                  hidden.dispatchEvent(new Event('input', { bubbles: true }));
                  hidden.dispatchEvent(new Event('change', { bubbles: true }));
                }
                return true;
                """,
                qty
            )
            if typed:
                time.sleep(2.0)
                return True
        except Exception:
            pass

        # Strategy 2: Popup dropdown selection
        try:
            clicked_trigger = self.driver.execute_script(
                """
                const trigger = window.__discountLadderQtyHelpers ? window.__discountLadderQtyHelpers.visibleBuyBoxQtyTrigger() : null;
                if (trigger) {
                  trigger.click();
                  return true;
                }
                return false;
                """
            )
            if clicked_trigger:
                time.sleep(0.5)
                clicked_option = self.driver.execute_script(
                    """
                    const opt = window.__discountLadderQtyHelpers ? window.__discountLadderQtyHelpers.visibleQuantityOption(arguments[0]) : null;
                    if (opt) {
                      opt.click();
                      return true;
                    }
                    return false;
                    """,
                    qty
                )
                if clicked_option:
                    time.sleep(2.0)
                    return True
        except Exception:
            pass

        # Strategy 3: Select dropdown fallback
        try:
            selected = self.driver.execute_script(
                """
                const qty = arguments[0];
                const select = window.__discountLadderQtyHelpers ? window.__discountLadderQtyHelpers.pickSelect(qty) : document.querySelector('#quantity');
                if (!select) return false;
                const opt = window.__discountLadderQtyHelpers ? window.__discountLadderQtyHelpers.optionForQty(select, qty) : null;
                const val = opt ? opt.value : String(qty);
                select.value = val;
                select.dispatchEvent(new Event('input', { bubbles: true }));
                select.dispatchEvent(new Event('change', { bubbles: true }));
                return true;
                """,
                qty
            )
            if selected:
                time.sleep(2.0)
                return True
        except Exception:
            pass

        return False

    def has_see_all_buying_options(self) -> bool:
        """Checks if the page displays 'See All Buying Options' or high price notice."""
        try:
            return bool(self.driver.execute_script("""
                const selectors = [
                    "#buybox-seeAllBuyingOffer",
                    "#buybox-seeAllBuyingOffer-announce",
                    "a[href*='buyingOptions']",
                    "a[href*='buying_options']",
                    "input[name='submit.see-all-buying-choices']",
                    "#all-buying-options-announce",
                    "#all-buying-options",
                    "#unqualifiedBuyBox_feature_div",
                    "[data-action='show-all-offers-display']",
                    "#aod-ingress-link",
                    "#olpLinkWidget_feature_div a"
                ];
                for (const sel of selectors) {
                    const el = document.querySelector(sel);
                    if (el && (el.offsetWidth > 0 || el.offsetHeight > 0)) return true;
                }
                const candidates = document.querySelectorAll("a, button, span.a-button, span.a-button-inner");
                for (const el of candidates) {
                    const text = (el.textContent || "").trim().toLowerCase();
                    if (text.includes("see all buying option") || text.includes("all buying option")) return true;
                }
                return false;
            """))
        except Exception:
            return False

    def find_and_click_see_all_buying_options(self) -> bool:
        """
        Finds and clicks the 'See All Buying Options' button to open the AOD side panel.
        Supports products where Buy Box is suppressed (e.g. 'High price' warning).
        """
        logger.info("Checking for 'See All Buying Options' button...")
        try:
            clicked = self.driver.execute_script(
                """
                const selectors = [
                    "#buybox-seeAllBuyingOffer",
                    "#buybox-seeAllBuyingOffer-announce",
                    "#all-buying-options-announce",
                    "#all-buying-options",
                    "a[href*='buyingOptions']",
                    "a[href*='all-buying-options']",
                    "a[href*='aod=1']",
                    "a[href*='bulk']",
                    "input[name='submit.see-all-buying-choices']",
                    "#unqualifiedBuyBox_feature_div a",
                    "#unqualifiedBuyBox_feature_div button",
                    "[data-action='show-all-offers-display']",
                    "#aod-ingress-link",
                    "#olpLinkWidget_feature_div a",
                    "#moreBuyingChoices_feature_div a",
                    "#olp-upd-new a",
                    "a[href*='olp']",
                    "#exports_desktop_qualifiedBuybox_buyNow_feature_div ~ div a",
                    "#desktop_buybox a[href*='buyingOptions']",
                    "#desktop_buybox a[href*='offer-listing']"
                ];
                for (const sel of selectors) {
                    const el = document.querySelector(sel);
                    if (el && (el.offsetWidth > 0 || el.offsetHeight > 0 || el.getClientRects().length > 0)) {
                        if (el.tagName === 'A') {
                            el.removeAttribute('target');
                            el.target = '_self';
                        }
                        el.scrollIntoView({block: 'center'});
                        el.click();
                        return true;
                    }
                }
                const candidates = document.querySelectorAll(
                    "#unqualifiedBuyBox_feature_div a, #unqualifiedBuyBox_feature_div button, #desktop_buybox button, #desktop_buybox a, #buybox button, #buybox a, #exports_desktop_qualifiedBuybox_buyNow_feature_div a, #tabular-buybox a"
                );
                for (const el of candidates) {
                    const text = (el.textContent || el.value || "").trim().toLowerCase();
                    if (
                        text.includes("see all buying option") ||
                        text.includes("all buying option") ||
                        text.includes("buying choices") ||
                        text.includes("buying in bulk") ||
                        text.includes("buy in bulk") ||
                        text.includes("other sellers on amazon")
                    ) {
                        if (el.tagName === 'A') {
                            el.removeAttribute('target');
                            el.target = '_self';
                        }
                        el.scrollIntoView({block: 'center'});
                        el.click();
                        return true;
                    }
                }
                return false;
                """
            )
            if clicked:
                logger.info("Clicked 'See All Buying Options' button. Waiting for side panel...")
                time.sleep(2.0)
                try:
                    side_panel = WebDriverWait(self.driver, 6).until(
                        EC.visibility_of_element_located((By.ID, "aod-offer-list"))
                    )
                    if side_panel.is_displayed():
                        logger.info("Side panel successfully opened via 'See All Buying Options'.")
                        try:
                            WebDriverWait(self.driver, 4).until(
                                EC.presence_of_element_located((By.CSS_SELECTOR, "#aod-pinned-offer, #aod-offer"))
                            )
                        except Exception:
                            pass
                        return True
                except Exception:
                    pass
        except Exception as exc:
            logger.debug("Error attempting to click 'See All Buying Options': %s", exc)
        return False

    def open_direct_offers_panel(self, asin: str) -> bool:
        """Open Amazon's AOD side panel when the detail page has no offer link."""
        self.ensure_valid_window()
        aod_url = f"{self.base_url}/dp/{asin}/ref=olp-opf-redir?aod=1&th=1"
        logger.info("Opening the direct offers-panel URL: %s", aod_url)
        try:
            self.driver.get(aod_url)
            WebDriverWait(self.driver, 12).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            if self.is_continue_shopping_page():
                self.handle_continue_shopping_if_present(reopen_url=aod_url)
            if self.check_auth_or_captcha() != "OK":
                return False
            panel = WebDriverWait(self.driver, 12).until(
                EC.visibility_of_element_located((By.ID, "aod-offer-list"))
            )
            if panel.is_displayed():
                logger.info("Offers side panel opened through direct AOD URL.")
                try:
                    WebDriverWait(self.driver, 4).until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, "#aod-pinned-offer, #aod-offer"))
                    )
                except Exception:
                    pass
                return True
        except Exception as error:
            logger.warning("Direct offers-panel URL did not open the AOD panel: %s", error)
        return False

    def is_continue_shopping_page(self) -> bool:
        """
        Determines whether the current page is Amazon's 'Continue shopping' interstitial/challenge screen.
        Matches:
          1. The new challenge interstitial: 'Check the box to continue' / 'I am human' with 'Continue shopping' button.
          2. The classic interstitial: 'Click the button below to continue shopping'.
          3. Any challenge page containing 'continue shopping' along with challenge indicators ('check the box', 'i am human', 'click the button').
        """
        try:
            body_text = (self.driver.find_element(By.TAG_NAME, "body").text or "").lower()
        except Exception:
            try:
                body_text = (self.driver.page_source or "").lower()
            except Exception:
                body_text = ""

        if not body_text:
            return False

        # 1. New Amazon Challenge: "Check the box to continue" or "I am human"
        if "check the box to continue" in body_text or ("i am human" in body_text and "continue shopping" in body_text):
            return True

        if "check the box to continue" in body_text or "i am human" in body_text:
            return True

        # 2. Classic Amazon interstitial: exact phrase from Amazon's notice box
        if "click the button below to continue shopping" in body_text:
            return True

        # 3. Secondary check: 'continue shopping' with challenge indicators or short challenge page
        if "continue shopping" in body_text:
            if any(k in body_text for k in ["check the box", "i am human", "click the button", "robot", "automated access", "characters"]):
                return True
            if len(body_text) < 2500:
                return True

        return False

    def find_continue_shopping_button(self):
        """
        Finds a 'Continue shopping' button or submit element on the page.
        Returns the WebElement if found, or None.
        """
        selectors = [
            "input[type='submit']",
            "button",
            ".a-button-input",
            "form button",
            "a.a-button-text",
            ".a-button",
            "span.a-button-inner",
            "[role='button']",
        ]
        for sel in selectors:
            try:
                elements = self.driver.find_elements(By.CSS_SELECTOR, sel)
                for el in elements:
                    if not el.is_displayed():
                        continue
                    txt = (el.text or el.get_attribute("textContent") or el.get_attribute("value") or "").strip().lower()
                    if "continue shopping" in txt:
                        return el
            except Exception:
                continue

        # If on the interstitial page and there is an input or button
        if self.is_continue_shopping_page():
            for sel in ["input[type='submit']", "button", ".a-button-input", "form"]:
                try:
                    el = self.driver.find_element(By.CSS_SELECTOR, sel)
                    if el.is_displayed():
                        return el
                except Exception:
                    pass

        try:
            return self.driver.execute_script(
                """
                const xpath = "//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'continue shopping')]";
                const matching = document.evaluate(xpath, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
                for (let i = 0; i < matching.snapshotLength; i++) {
                    const el = matching.snapshotItem(i);
                    const btn = el.closest('button, a, input, form, [role="button"], .a-button') || el;
                    if (btn && btn.offsetWidth > 0 && btn.offsetHeight > 0) {
                        return btn;
                    }
                }
                return null;
                """
            )
        except Exception:
            pass
        return None

    def _check_i_am_human_checkbox(self) -> bool:
        """
        Locates and checks the 'I am human' checkbox on Amazon's challenge screen.
        Handles native checkboxes, custom checkbox elements, labels, and iframes.
        """
        logger.info("Checking for 'I am human' checkbox on Amazon challenge screen...")
        js_check_script = """
        (function() {
            function triggerCheck(el) {
                if (!el) return false;
                try { el.focus(); } catch (e) {}
                const events = ['mouseover', 'mouseenter', 'mousedown', 'mouseup', 'click'];
                for (const ev of events) {
                    try {
                        el.dispatchEvent(new MouseEvent(ev, { bubbles: true, cancelable: true, view: window }));
                    } catch (e) {}
                }
                if (el.tagName === 'INPUT' && el.type === 'checkbox') {
                    if (!el.checked) {
                        try {
                            el.checked = true;
                            el.dispatchEvent(new Event('change', { bubbles: true }));
                            el.dispatchEvent(new Event('input', { bubbles: true }));
                        } catch (e) {}
                    }
                } else if (el.getAttribute('role') === 'checkbox') {
                    try {
                        el.setAttribute('aria-checked', 'true');
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                    } catch (e) {}
                }
                return true;
            }

            // 1. Direct search for checkbox near 'I am human' text
            const textNodes = document.querySelectorAll("label, span, div, p, b, strong, a");
            for (const el of textNodes) {
                const txt = (el.textContent || '').trim().toLowerCase();
                if (txt === 'i am human' || txt.includes('i am human') || txt.includes('am human')) {
                    const label = el.closest('label');
                    if (label) {
                        const targetId = label.getAttribute('for');
                        if (targetId) {
                            const inp = document.getElementById(targetId);
                            if (inp && !inp.checked) {
                                triggerCheck(inp);
                                return "checked_label_for_input";
                            }
                        }
                        const inpInside = label.querySelector("input[type='checkbox'], input, [role='checkbox']");
                        if (inpInside) {
                            triggerCheck(inpInside);
                            return "checked_input_in_label";
                        }
                        triggerCheck(label);
                        return "clicked_label";
                    }

                    const container = el.closest("div, form, li, section") || el.parentElement;
                    if (container) {
                        const cb = container.querySelector("input[type='checkbox'], [role='checkbox'], .a-checkbox input");
                        if (cb) {
                            triggerCheck(cb);
                            return "checked_container_cb";
                        }
                    }
                    triggerCheck(el);
                    return "clicked_human_el";
                }
            }

            // 2. Any unchecked checkbox on the interstitial challenge page
            const cbs = document.querySelectorAll("input[type='checkbox'], [role='checkbox']");
            for (const cb of cbs) {
                const isChecked = cb.checked || cb.getAttribute('aria-checked') === 'true';
                if (!isChecked) {
                    triggerCheck(cb);
                    return "checked_page_checkbox";
                }
            }

            // 3. Search inside iframes
            const iframes = document.querySelectorAll("iframe");
            for (let i = 0; i < iframes.length; i++) {
                try {
                    const idoc = iframes[i].contentDocument || iframes[i].contentWindow.document;
                    if (idoc) {
                        const icb = idoc.querySelector("input[type='checkbox'], [role='checkbox']");
                        if (icb && (!icb.checked && icb.getAttribute('aria-checked') !== 'true')) {
                            triggerCheck(icb);
                            return "checked_iframe_checkbox_" + i;
                        }
                        const iEls = idoc.querySelectorAll("label, span, div");
                        for (const iel of iEls) {
                            if ((iel.textContent || '').toLowerCase().includes('human')) {
                                triggerCheck(iel);
                                return "clicked_iframe_human_" + i;
                            }
                        }
                    }
                } catch (e) {}
            }

            return null;
        })();
        """
        try:
            res = self.driver.execute_script(js_check_script)
            if res:
                logger.info(f"Successfully checked 'I am human' checkbox via JavaScript: {res}")
                return True
        except Exception as e:
            logger.debug(f"JS check 'I am human' exception: {e}")

        # Selenium fallback:
        xpaths = [
            "//input[@type='checkbox']",
            "//*[@role='checkbox']",
            "//label[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'human')]",
            "//*[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'i am human')]",
            "//*[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'i am human')]/preceding::input[@type='checkbox'][1]",
            "//*[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'i am human')]/ancestor::label",
            "//*[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'check the box')]/following::input[@type='checkbox'][1]",
        ]
        for xp in xpaths:
            try:
                elements = self.driver.find_elements(By.XPATH, xp)
                for el in elements:
                    if el.is_displayed():
                        try:
                            self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
                            time.sleep(0.1)
                            self.driver.execute_script("arguments[0].click();", el)
                            logger.info(f"Checked 'I am human' via arguments[0].click() with XPath: {xp}")
                            return True
                        except Exception:
                            el.click()
                            logger.info(f"Checked 'I am human' via native click() with XPath: {xp}")
                            return True
            except Exception:
                continue

        # Check inside iframes via Selenium frame switching
        try:
            iframes = self.driver.find_elements(By.TAG_NAME, "iframe")
            for idx, frame in enumerate(iframes):
                try:
                    self.driver.switch_to.frame(frame)
                    cb_elements = self.driver.find_elements(By.CSS_SELECTOR, "input[type='checkbox'], [role='checkbox'], label")
                    for cb in cb_elements:
                        if cb.is_displayed():
                            self.driver.execute_script("arguments[0].click();", cb)
                            logger.info(f"Checked 'I am human' inside iframe {idx}")
                            self.driver.switch_to.default_content()
                            return True
                    self.driver.switch_to.default_content()
                except Exception:
                    self.driver.switch_to.default_content()
        except Exception:
            pass

        return False

    def _click_continue_shopping_button(self) -> bool:
        """
        Robustly clicks the 'Continue shopping' button or submits its form.
        First checks the 'I am human' checkbox if present.
        Tries JavaScript targeted clicking/form submission first, followed by Selenium clicks.
        """
        logger.info("Attempting to handle challenge: checking 'I am human' box and clicking 'Continue shopping'...")
        # Step 1: Ensure 'I am human' checkbox is checked!
        self._check_i_am_human_checkbox()
        time.sleep(0.8)

        js_click_script = """
        (function() {
            // 1. Check for submit button or input inside form
            const submitEls = document.querySelectorAll("input[type='submit'], button[type='submit'], .a-button-input, form button");
            for (const el of submitEls) {
                try {
                    el.focus();
                    el.click();
                    return "clicked_submit_element";
                } catch (e) {}
            }

            // Helper to enable button and click it
            function enableAndClick(btn) {
                if (!btn) return false;
                try {
                    btn.removeAttribute('disabled');
                    btn.disabled = false;
                    btn.classList.remove('a-button-disabled', 'disabled');
                    if (btn.tagName === 'A') {
                        btn.removeAttribute('target');
                        btn.target = '_self';
                    }
                    btn.focus();
                    btn.click();
                    return true;
                } catch (e) {
                    return false;
                }
            }

            // 2. Elements with text containing 'continue shopping'
            const allEls = document.querySelectorAll("button, a, input, [role='button'], .a-button, span.a-button-inner, span, div");
            for (const el of allEls) {
                const txt = (el.textContent || el.value || el.getAttribute('aria-label') || '').trim().toLowerCase();
                if (txt === 'continue shopping' || txt.includes('continue shopping')) {
                    const form = el.closest('form');
                    const btn = el.closest('button, a, [role="button"], input') ||
                                el.querySelector('button, input, a') ||
                                (form ? form.querySelector('input[type="submit"], button, .a-button-input') : null) ||
                                el;
                    if (enableAndClick(btn)) {
                        return "clicked_continue_shopping_btn";
                    }
                    if (form) {
                        try {
                            form.submit();
                            return "submitted_continue_shopping_form";
                        } catch (e) {}
                    }
                }
            }

            // 3. Any form on page
            if (document.forms.length > 0) {
                try {
                    document.forms[0].submit();
                    return "submitted_first_form";
                } catch (e) {}
            }
            return null;
        })();
        """
        try:
            res = self.driver.execute_script(js_click_script)
            if res:
                logger.info(f"Successfully executed Continue shopping via JavaScript: {res}")
                return True
        except Exception as e:
            logger.debug(f"JS Continue shopping script exception: {e}")

        # Selenium fallback:
        btn = self.find_continue_shopping_button()
        if btn:
            try:
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn)
                time.sleep(0.2)
                self.driver.execute_script("arguments[0].click();", btn)
                logger.info("Clicked 'Continue shopping' button via arguments[0].click()")
                return True
            except Exception:
                try:
                    btn.click()
                    logger.info("Clicked 'Continue shopping' button via native click()")
                    return True
                except Exception as click_err:
                    logger.warning(f"Native click failed: {click_err}")

        # Direct form submit fallback via Selenium
        try:
            forms = self.driver.find_elements(By.TAG_NAME, "form")
            if forms:
                forms[0].submit()
                logger.info("Submitted interstitial form directly via Selenium forms[0].submit()")
                return True
        except Exception as e:
            logger.debug(f"Selenium form submit failed: {e}")

        return False

    def _wait_for_home_redirect(self, timeout: float = 12.0) -> bool:
        """
        Waits for Amazon Business to redirect to the home screen after clicking 'Continue shopping'.
        """
        logger.info("Waiting for Amazon Business to redirect to home screen...")
        start_time = time.time()
        while time.time() - start_time < timeout:
            time.sleep(0.5)
            try:
                if not self.is_continue_shopping_page():
                    logger.info(f"Redirected away from interstitial screen (URL: {self.driver.current_url})")
                    return True
            except Exception:
                pass
        logger.warning(f"Timed out after {timeout}s waiting for home screen redirect")
        return False

    def handle_continue_shopping_if_present(
        self, reopen_url: Optional[str] = None, max_retries: int = 3
    ) -> bool:
        """
        Checks if the Amazon 'Continue shopping' interstitial screen is displayed.
        If displayed:
          1. Sets self.use_sbo_mode = True (persistent across all onward products).
          2. Clicks the 'Continue shopping' button.
          3. Waits for redirect to the home screen.
          4. If reopen_url is provided, re-opens the target link.
          5. If the screen occurs more than once, repeats the sequence up to max_retries.
        """
        handled = False
        for attempt in range(max_retries):
            if not self.is_continue_shopping_page():
                break

            handled = True
            self.use_sbo_mode = True
            logger.info(
                f"Amazon Business 'Continue shopping' screen detected (attempt {attempt + 1}/{max_retries})! "
                "Clicking 'Continue shopping' button and enabling SBO mode for normal products..."
            )

            self._click_continue_shopping_button()

            # Wait for Amazon to move to home screen
            self._wait_for_home_redirect(timeout=12.0)
            time.sleep(2.5)

            if reopen_url:
                logger.info(f"Re-opening link after home screen redirection: {reopen_url}")
                try:
                    self.driver.get(reopen_url)
                    time.sleep(2.0)
                except Exception as nav_err:
                    logger.error(f"Failed to reopen link {reopen_url}: {nav_err}")

        return handled

    def _scrape_side_panel_offers(
        self,
        asin: str,
        max_quantity: int,
        main_seller: str = "",
        main_price: float = 0.0,
    ) -> Dict[str, Any]:
        """
        Scrapes competitor offer and quantity discount tiers from an already opened AOD side panel.
        Used before captcha for all products to reliably extract actual discount pricing.
        """
        self.ensure_valid_window()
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
        offers = self.driver.find_elements(By.CSS_SELECTOR, "#aod-pinned-offer, #aod-offer")
        if not offers:
            result["error_msg"] = "Empty side panel offers list"
            return result

        first_offer = offers[0]
        base_price = 0.0
        for p_sel in [".a-price .a-offscreen", ".a-price", ".a-color-price"]:
            try:
                p_el = first_offer.find_element(By.CSS_SELECTOR, p_sel)
                base_price = clean_price(p_el.get_attribute("textContent"))
                if base_price > 0:
                    break
            except Exception:
                continue

        self.expand_see_more_in_offer(first_offer)
        base_seller = ""
        for s_sel in [
            "#aod-offer-soldBy a[href*='seller=']",
            "#aod-offer-soldBy a[href*='/sp?']",
            "#aod-offer-soldBy a",
            "#aod-pinned-offer-soldBy a[href*='seller=']",
            "#aod-pinned-offer-soldBy a",
            "a[href*='seller=']",
            "a[href*='/shops/']",
            "a[href*='/sp?seller=']",
            "[tabular-attribute-name='Sold by'] a",
            "[tabular-attribute-name='Sold by'] span",
            "#aod-pinned-offer-soldBy",
            "#aod-offer-soldBy",
            "[id*='soldBy'] a",
            "[id*='soldBy'] span",
            "[id*='soldBy']",
            "#sellerProfileTriggerId",
            "[id*='merchant']"
        ]:
            try:
                s_el = first_offer.find_element(By.CSS_SELECTOR, s_sel)
                text = s_el.get_attribute("textContent").strip()
                if text:
                    cleaned = clean_seller_name(text)
                    if cleaned and cleaned.lower() not in ("sold by", "seller", "amazon", "see more", "details", "see details"):
                        base_seller = cleaned
                        break
            except Exception:
                continue

        if (not base_seller or base_seller.lower() == "amazon") and main_seller and main_seller.lower() != "amazon":
            base_seller = main_seller
        elif not base_seller:
            base_seller = "Amazon"

        if base_price <= 0.0 and main_price > 0.0:
            base_price = main_price
        elif base_price <= 0.0:
            base_price = parse_base_price(self.driver.page_source)

        if base_price <= 0.0:
            result["error_msg"] = "Base price not found in side panel"
            result["screenshot_path"] = self.capture_error_screenshot(asin, "no_price")
            return result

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

        test_qtys = list(range(2, max_quantity + 1))
        logger.info(f"Checking quantity discounts via side panel for ASIN {asin} through Qty {max_quantity}...")

        for qty in test_qtys:
            try:
                input_el = self.driver.find_element(By.ID, "aod-qty-selector")
                input_el.clear()
                input_el.send_keys(Keys.CONTROL + "a")
                input_el.send_keys(Keys.BACKSPACE)
                input_el.send_keys(str(qty))
                input_el.send_keys(Keys.ENTER)
                time.sleep(2.0)
                offers = self.driver.find_elements(By.CSS_SELECTOR, "#aod-pinned-offer, #aod-offer")
                if offers:
                    fo = offers[0]
                    self.expand_see_more_in_offer(fo)
                    p = 0.0
                    for p_sel in [".a-price .a-offscreen", ".a-price", ".a-color-price"]:
                        try:
                            p_el = fo.find_element(By.CSS_SELECTOR, p_sel)
                            p = clean_price(p_el.get_attribute("textContent"))
                            if p > 0:
                                break
                        except Exception:
                            continue
                    s = "Amazon"
                    for s_sel in [
                        "#aod-offer-soldBy a[href*='seller=']",
                        "#aod-offer-soldBy a[href*='/sp?']",
                        "#aod-offer-soldBy a",
                        "#aod-pinned-offer-soldBy a[href*='seller=']",
                        "#aod-pinned-offer-soldBy a",
                        "a[href*='seller=']",
                        "a[href*='/shops/']",
                        "a[href*='/sp?seller=']",
                        "[tabular-attribute-name='Sold by'] a",
                        "[tabular-attribute-name='Sold by'] span",
                        "#aod-pinned-offer-soldBy",
                        "#aod-offer-soldBy",
                        "[id*='soldBy'] a",
                        "[id*='soldBy'] span",
                        "[id*='soldBy']",
                        "#sellerProfileTriggerId",
                        "[id*='merchant']"
                    ]:
                        try:
                            s_el = fo.find_element(By.CSS_SELECTOR, s_sel)
                            t = s_el.get_attribute("textContent").strip()
                            if t:
                                c = clean_seller_name(t)
                                if c and c.lower() not in ("sold by", "seller", "amazon", "see more", "details", "see details"):
                                    s = c
                                    break
                        except Exception:
                            continue
                    price, seller = p, s
                else:
                    price, seller = 0.0, "Amazon"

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
                logger.warning(f"Error checking Qty {qty} via side panel: {loop_err}")

        # Restore quantity to 1
        try:
            input_el = self.driver.find_element(By.ID, "aod-qty-selector")
            input_el.clear()
            input_el.send_keys(Keys.CONTROL + "a")
            input_el.send_keys(Keys.BACKSPACE)
            input_el.send_keys("1")
            input_el.send_keys(Keys.ENTER)
        except Exception:
            pass

        # Build B2B tiers
        b2b_tiers = []
        for idx, r in enumerate(all_ranges):
            if r["start_qty"] > 1:
                if r["start_qty"] == r["end_qty"]:
                    desc = f"QTY {r['start_qty']} | ${r['price']:.2f} | {r['seller']}"
                else:
                    if idx == len(all_ranges) - 1 and observations[-1]["qty"] == max_quantity:
                        desc = f"QTY {r['start_qty']}++ | ${r['price']:.2f} | {r['seller']}"
                    else:
                        desc = f"QTY {r['start_qty']}-{r['end_qty']} | ${r['price']:.2f} | {r['seller']}"
                b2b_tiers.append({
                    "qty": r["start_qty"],
                    "price": r["price"],
                    "desc": desc
                })

        result["b2b_tiers"] = b2b_tiers[:5]
        result["observations"] = observations
        result["scan_complete"] = bool(
            observations and observations[-1]["qty"] == max_quantity
        )
        logger.info(f"Successfully scraped B2B Tiers via side panel: {result['b2b_tiers']}")
        return result

    def _wait_and_extract_sbo_price(self, timeout: float = 2.5) -> Dict[str, Any]:
        """
        Immediately extracts price and seller as soon as the Buy Box price element appears in DOM,
        eliminating arbitrary 5-10 second delays when navigating between SBO quantity links.
        """
        js_fast_price = r"""
        return (() => {
            const priceSel = [
                '#corePrice_feature_div .a-price .a-offscreen',
                '#corePriceDisplay_desktop_feature_div .a-price .a-offscreen',
                '.priceToPay .a-offscreen',
                '.apex-pricetopay-value .a-offscreen',
                '#price_inside_buybox',
                '#newBuyBoxPrice',
                '#priceblock_ourprice',
                '#priceblock_dealprice',
                '.a-price .a-offscreen',
                '.a-color-price'
            ];
            let priceRaw = null;
            for (const sel of priceSel) {
                const el = document.querySelector(sel);
                if (el) {
                    const t = (el.textContent || '').trim();
                    if (t && /\d/.test(t)) {
                        priceRaw = t;
                        break;
                    }
                }
            }

            const merchantEl = document.querySelector('#merchant-info') ||
                               document.querySelector('[offer-display-feature-name="desktop-merchant-info"]') ||
                               document.querySelector('#tabular-buybox');
            const merchant = merchantEl ? (merchantEl.textContent || '').replace(/\s+/g, ' ').trim() : null;

            const directSellerEl = document.querySelector('#sellerProfileTriggerId') ||
                                   document.querySelector('#merchant-info a[href*="seller"]') ||
                                   document.querySelector('#merchant-info a[href*="/sp?"]') ||
                                   document.querySelector('#merchant-info a') ||
                                   document.querySelector('[tabular-attribute-name="Sold by"] a') ||
                                   document.querySelector('[tabular-attribute-name="Sold by"] span');
            const directSeller = directSellerEl ? (directSellerEl.textContent || '').replace(/\s+/g, ' ').trim() : null;

            let isChallenge = false;
            if (!priceRaw) {
                const bodySnippet = (document.body ? document.body.innerText || '' : '').substring(0, 1500).toLowerCase();
                if (bodySnippet.includes('check the box to continue') || bodySnippet.includes('i am human') || bodySnippet.includes('continue shopping')) {
                    isChallenge = true;
                }
            }

            return {
                priceRaw,
                merchant,
                directSeller,
                isChallenge
            };
        })();
        """
        start = time.time()
        while time.time() - start < timeout:
            try:
                data = self.driver.execute_script(js_fast_price)
                if data:
                    if data.get("isChallenge"):
                        return {"price": 0.0, "seller": "", "is_challenge": True}
                    price_raw = str(data.get("priceRaw") or "")
                    price_val = clean_price(price_raw)
                    if price_val <= 0:
                        price_val = money_to_float(price_raw) or 0.0
                    if price_val > 0:
                        seller = data.get("directSeller") or ""
                        merchant = data.get("merchant") or ""
                        if not seller and merchant:
                            match = re.search(
                                r"(?:sold\s+by|ships\s+from\s+and\s+sold\s+by)\s*:?[\s-]*(.+?)(?:\s+(?:and\s+)?(?:fulfilled\s+by|ships\s+from|seller\s+credentials|business\s+hour|return\s+policy|\.|\$))",
                                merchant,
                                flags=re.I,
                            )
                            seller = match.group(1) if match else merchant
                        return {
                            "price": price_val,
                            "seller": clean_seller_name(seller),
                            "is_challenge": False,
                        }
            except Exception:
                pass
            time.sleep(0.1)

        fallback = self.extract_offer_data()
        fallback["is_challenge"] = False
        return fallback

    def _scrape_via_sbo_links(
        self, asin: str, max_quantity: int = 30, continue_btn=None
    ) -> Dict[str, Any]:
        """
        Scrapes quantity discount tiers exclusively via direct sbo links:
        https://www.amazon.com/dp/{asin}?th=1&qty={qty}&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D
        Price and seller are read directly from the main screen buybox without opening the side panel.
        Handles interstitial 'Continue shopping' screens whenever they appear.
        """
        self.ensure_valid_window()
        self.use_sbo_mode = True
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

        qty1_url = f"{self.base_url}/dp/{asin}?th=1&qty=1&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D"

        # 1. If currently on interstitial or continue_btn provided, resolve it first
        if continue_btn or self.is_continue_shopping_page():
            self.handle_continue_shopping_if_present()

        # Always navigate to Qty 1 direct link
        logger.info(f"Navigating to Qty 1 direct link: {qty1_url}")
        try:
            self.driver.get(qty1_url)
            WebDriverWait(self.driver, 10).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
        except Exception as nav_err:
            result["error_msg"] = f"Failed to navigate to direct Qty 1 link: {nav_err}"
            return result

        # Immediately extract Qty 1 price as soon as DOM loads
        qty1_offer = self._wait_and_extract_sbo_price(timeout=2.5)
        if qty1_offer.get("is_challenge") or self.is_continue_shopping_page():
            self.handle_continue_shopping_if_present(reopen_url=qty1_url)
            qty1_offer = self._wait_and_extract_sbo_price(timeout=2.5)

        self.set_us_zip_code("77713")

        # Extract base offer from main screen Buy Box
        main_data = qty1_offer if qty1_offer.get("price", 0.0) > 0 else self.extract_offer_data()
        base_price = main_data.get("price", 0.0)
        base_seller = main_data.get("seller", "") or "Amazon"

        if base_price <= 0.0:
            base_price = parse_base_price(self.driver.page_source)

        if base_price <= 0.0:
            # Check if interstitial appeared again before giving up
            if self.is_continue_shopping_page():
                self.handle_continue_shopping_if_present(reopen_url=qty1_url)
                main_data = self.extract_offer_data()
                base_price = main_data.get("price", 0.0)
                base_seller = main_data.get("seller", "") or "Amazon"
                if base_price <= 0.0:
                    base_price = parse_base_price(self.driver.page_source)

        # If base_price <= 0.0, this is a suppressed Buy Box product!
        # Suppressed Buy Box products CANNOT be checked via SBO links.
        # Skip SBO links for this product and fall back to side panel scraping!
        if base_price <= 0.0:
            logger.info(
                f"Suppressed Buy Box detected on ASIN {asin} (no Buy Box on main screen via SBO). "
                "Skipping SBO links for this product and opening side panel..."
            )
            is_suppressed = self.find_and_click_see_all_buying_options()
            if not is_suppressed:
                if self.open_direct_offers_panel(asin):
                    is_suppressed = True

            if is_suppressed:
                logger.info(
                    f"Skipping SBO links for suppressed Buy Box ASIN {asin}. Checking through side panel!"
                )
                return self._scrape_side_panel_offers(asin, max_quantity)

            result["error_msg"] = "Base price not found on main screen via direct sbo link"
            result["screenshot_path"] = self.capture_error_screenshot(asin, "no_price_sbo")
            return result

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

        # 3. Query Qty 2 up to max_quantity via direct sbo links
        test_qtys = list(range(2, max_quantity + 1))
        logger.info(f"Checking quantity discounts via direct sbo links for ASIN {asin} through Qty {max_quantity}...")

        for qty in test_qtys:
            try:
                self.ensure_valid_window()
                # Fast debounce: open next link within 1 to 2 seconds
                time.sleep(1.0)

                qty_url = f"{self.base_url}/dp/{asin}?th=1&qty={qty}&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D"
                self.driver.get(qty_url)

                # Immediately read price on that quantity as soon as page loads
                offer_data = self._wait_and_extract_sbo_price(timeout=2.5)
                if offer_data.get("is_challenge"):
                    self.handle_continue_shopping_if_present(reopen_url=qty_url)
                    offer_data = self._wait_and_extract_sbo_price(timeout=2.5)

                price = offer_data.get("price", 0.0)
                seller = offer_data.get("seller", "") or "Amazon"

                if price <= 0.0:
                    fallback_data = self.extract_offer_data()
                    price = fallback_data.get("price", 0.0)
                    seller = fallback_data.get("seller", "") or "Amazon"
                    if price <= 0.0:
                        price = parse_base_price(self.driver.page_source)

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
                logger.warning(f"Error checking Qty {qty} via sbo link: {loop_err}")

        # 4. Build B2B tiers
        b2b_tiers = []
        for idx, r in enumerate(all_ranges):
            if r["start_qty"] > 1:
                if r["start_qty"] == r["end_qty"]:
                    desc = f"QTY {r['start_qty']} | ${r['price']:.2f} | {r['seller']}"
                else:
                    if idx == len(all_ranges) - 1 and observations[-1]["qty"] == max_quantity:
                        desc = f"QTY {r['start_qty']}++ | ${r['price']:.2f} | {r['seller']}"
                    else:
                        desc = f"QTY {r['start_qty']}-{r['end_qty']} | ${r['price']:.2f} | {r['seller']}"
                b2b_tiers.append({
                    "qty": r["start_qty"],
                    "price": r["price"],
                    "desc": desc
                })

        result["b2b_tiers"] = b2b_tiers[:5]
        result["observations"] = observations
        result["scan_complete"] = bool(
            observations and observations[-1]["qty"] == max_quantity
        )
        logger.info(f"Successfully scraped B2B Tiers via sbo links: {result['b2b_tiers']}")
        return result

    def scrape_asin_details(
        self, asin: str, link: str = "", max_quantity: int = 30
    ) -> Dict[str, Any]:
        """
        Scrapes detail price, quantity discount ranges, and seller names.
        Respects dynamic max_quantity calculated from product package weight.
        """
        max_quantity = max(1, min(30, int(max_quantity)))

        # Ensure valid window before starting scrape
        self.ensure_valid_window()

        # SBO Mode: if previously triggered by Continue Shopping screen or captcha,
        # bot only uses direct sbo links.
        if self.use_sbo_mode:
            logger.info(
                f"SBO mode active (triggered after captcha): checking ASIN {asin} only via direct sbo links."
            )
            return self._scrape_via_sbo_links(asin, max_quantity)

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

        time.sleep(1.5)

        # Check if Amazon Business showed the 'Continue shopping' interstitial screen or captcha
        if self.is_continue_shopping_page():
            logger.info(
                f"Amazon Business 'Continue shopping' screen detected for ASIN {asin}! "
                "Activating SBO mode after captcha and checking via sbo link..."
            )
            self.use_sbo_mode = True
            qty1_url = f"{self.base_url}/dp/{asin}?th=1&qty=1&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D"
            self.handle_continue_shopping_if_present(reopen_url=qty1_url)
            return self._scrape_via_sbo_links(asin, max_quantity)

        self.set_us_zip_code("77713")

        status = self.check_auth_or_captcha()
        if status != "OK":
            # Check if Continue shopping button appeared during or after captcha check
            if self.is_continue_shopping_page():
                logger.info(
                    f"Amazon Business 'Continue shopping' screen detected during captcha check for ASIN {asin}! "
                    "Activating SBO mode after captcha and checking via sbo link..."
                )
                self.use_sbo_mode = True
                qty1_url = f"{self.base_url}/dp/{asin}?th=1&qty=1&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D"
                self.handle_continue_shopping_if_present(reopen_url=qty1_url)
                return self._scrape_via_sbo_links(asin, max_quantity)

            if status in ("CAPTCHA", "ROBOT_CHECK"):
                logger.info(
                    f"Captcha/Robot check detected ({status}) for ASIN {asin}! "
                    "Activating SBO mode after captcha and checking via sbo link..."
                )
                self.use_sbo_mode = True
                return self._scrape_via_sbo_links(asin, max_quantity)

            result["status"] = status
            result["error_msg"] = f"Verification block: {status}"
            result["screenshot_path"] = self.capture_error_screenshot(asin, status.lower())
            return result

        try:
            # Read main page Buy Box data first (useful for baseline seller and price)
            main_data = self.extract_offer_data()
            main_price = main_data.get("price", 0.0)
            if main_price <= 0.0:
                main_price = parse_base_price(self.driver.page_source)
            main_seller = main_data.get("seller", "")

            # Before captcha: always open the side panel to check discounts!
            logger.info("Before captcha: opening side panel to check discounts for ASIN %s...", asin)
            is_side_sheet = self.find_and_click_see_all_buying_options()
            if not is_side_sheet:
                logger.info("Navigating with /ref=olp-opf-redir?aod=1&th=1 to open side panel for ASIN %s...", asin)
                if self.open_direct_offers_panel(asin):
                    is_side_sheet = True

            # If Amazon showed challenge/interstitial during side panel interaction, switch to SBO mode
            if self.is_continue_shopping_page():
                logger.info(
                    f"Amazon Business 'Continue shopping' / 'I am human' screen detected when opening side panel for ASIN {asin}! "
                    "Checking 'I am human' box, clicking 'Continue shopping', activating SBO mode and checking via sbo link..."
                )
                self.use_sbo_mode = True
                qty1_url = f"{self.base_url}/dp/{asin}?th=1&qty=1&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D"
                self.handle_continue_shopping_if_present(reopen_url=qty1_url)
                return self._scrape_via_sbo_links(asin, max_quantity)

            if is_side_sheet:
                return self._scrape_side_panel_offers(asin, max_quantity, main_seller=main_seller, main_price=main_price)

            # Normal product with Buy Box: proceed directly with main page offer data!
            main_seller = main_data.get("seller", "")

            # 2. Extract Qty 1 base offer
            if False:
                offers = self.driver.find_elements(By.CSS_SELECTOR, "#aod-pinned-offer, #aod-offer")
                if not offers:
                    result["error_msg"] = "Empty side panel offers list"
                    return result
                first_offer = offers[0]
                base_price = 0.0
                for p_sel in [".a-price .a-offscreen", ".a-price", ".a-color-price"]:
                    try:
                        p_el = first_offer.find_element(By.CSS_SELECTOR, p_sel)
                        base_price = clean_price(p_el.get_attribute("textContent"))
                        if base_price > 0:
                            break
                    except Exception:
                        continue
                self.expand_see_more_in_offer(first_offer)
                base_seller = ""
                for s_sel in [
                    "#aod-offer-soldBy a[href*='seller=']",
                    "#aod-offer-soldBy a[href*='/sp?']",
                    "#aod-offer-soldBy a",
                    "#aod-pinned-offer-soldBy a[href*='seller=']",
                    "#aod-pinned-offer-soldBy a",
                    "a[href*='seller=']",
                    "a[href*='/shops/']",
                    "a[href*='/sp?seller=']",
                    "[tabular-attribute-name='Sold by'] a",
                    "[tabular-attribute-name='Sold by'] span",
                    "#aod-pinned-offer-soldBy",
                    "#aod-offer-soldBy",
                    "[id*='soldBy'] a",
                    "[id*='soldBy'] span",
                    "[id*='soldBy']",
                    "#sellerProfileTriggerId",
                    "[id*='merchant']"
                ]:
                    try:
                        s_el = first_offer.find_element(By.CSS_SELECTOR, s_sel)
                        text = s_el.get_attribute("textContent").strip()
                        if text:
                            cleaned = clean_seller_name(text)
                            if cleaned and cleaned.lower() not in ("sold by", "seller", "amazon", "see more", "details", "see details"):
                                base_seller = cleaned
                                break
                    except Exception:
                        continue
                if not base_seller or base_seller.lower() == "amazon":
                    if main_seller and main_seller.lower() != "amazon":
                        base_seller = main_seller
                    elif not base_seller:
                        base_seller = "Amazon"
            else:
                base_price = main_data.get("price", 0.0)
                base_seller = main_seller or "Amazon"

            if base_price <= 0.0:
                base_price = parse_base_price(self.driver.page_source)

            if base_price <= 0.0:
                result["error_msg"] = "Base price not found"
                result["screenshot_path"] = self.capture_error_screenshot(asin, "no_price")
                return result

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

            test_qtys = list(range(2, max_quantity + 1))
            logger.info(f"Checking quantity discounts for ASIN {asin} through Qty {max_quantity}...")

            for qty in test_qtys:
                try:
                    if is_side_sheet:
                        input_el = self.driver.find_element(By.ID, "aod-qty-selector")
                        input_el.clear()
                        input_el.send_keys(Keys.CONTROL + "a")
                        input_el.send_keys(Keys.BACKSPACE)
                        input_el.send_keys(str(qty))
                        input_el.send_keys(Keys.ENTER)
                        time.sleep(2.0)
                        offers = self.driver.find_elements(By.CSS_SELECTOR, "#aod-pinned-offer, #aod-offer")
                        if offers:
                            fo = offers[0]
                            self.expand_see_more_in_offer(fo)
                            p = 0.0
                            for p_sel in [".a-price .a-offscreen", ".a-price", ".a-color-price"]:
                                try:
                                    p_el = fo.find_element(By.CSS_SELECTOR, p_sel)
                                    p = clean_price(p_el.get_attribute("textContent"))
                                    if p > 0:
                                        break
                                except Exception:
                                    continue
                            s = "Amazon"
                            for s_sel in [
                                "#aod-offer-soldBy a[href*='seller=']",
                                "#aod-offer-soldBy a[href*='/sp?']",
                                "#aod-offer-soldBy a",
                                "#aod-pinned-offer-soldBy a[href*='seller=']",
                                "#aod-pinned-offer-soldBy a",
                                "a[href*='seller=']",
                                "a[href*='/shops/']",
                                "a[href*='/sp?seller=']",
                                "[tabular-attribute-name='Sold by'] a",
                                "[tabular-attribute-name='Sold by'] span",
                                "#aod-pinned-offer-soldBy",
                                "#aod-offer-soldBy",
                                "[id*='soldBy'] a",
                                "[id*='soldBy'] span",
                                "[id*='soldBy']",
                                "#sellerProfileTriggerId",
                                "[id*='merchant']"
                            ]:
                                try:
                                    s_el = fo.find_element(By.CSS_SELECTOR, s_sel)
                                    t = s_el.get_attribute("textContent").strip()
                                    if t:
                                        c = clean_seller_name(t)
                                        if c and c.lower() not in ("sold by", "seller", "amazon", "see more", "details", "see details"):
                                            s = c
                                            break
                                except Exception:
                                    continue
                            price, seller = p, s
                        else:
                            price, seller = 0.0, "Amazon"
                    else:
                        changed = self.change_quantity(qty)
                        if not changed:
                            # Fallback to navigating with qty query parameter
                            qty_url = f"{self.base_url}/dp/{asin}?th=1&qty={qty}"
                            self.driver.get(qty_url)
                            time.sleep(1.8)
                        
                        offer_data = self.extract_offer_data()
                        price = offer_data.get("price", 0.0)
                        seller = offer_data.get("seller", "Amazon")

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

            # Restore quantity to 1
            try:
                if is_side_sheet:
                    input_el = self.driver.find_element(By.ID, "aod-qty-selector")
                    input_el.clear()
                    input_el.send_keys(Keys.CONTROL + "a")
                    input_el.send_keys(Keys.BACKSPACE)
                    input_el.send_keys("1")
                    input_el.send_keys(Keys.ENTER)
                else:
                    self.change_quantity(1)
            except Exception:
                pass

            # Build B2B tiers
            b2b_tiers = []
            for idx, r in enumerate(all_ranges):
                if r["start_qty"] > 1:
                    if r["start_qty"] == r["end_qty"]:
                        desc = f"QTY {r['start_qty']} | ${r['price']:.2f} | {r['seller']}"
                    else:
                        if idx == len(all_ranges) - 1 and observations[-1]["qty"] == max_quantity:
                            desc = f"QTY {r['start_qty']}++ | ${r['price']:.2f} | {r['seller']}"
                        else:
                            desc = f"QTY {r['start_qty']}-{r['end_qty']} | ${r['price']:.2f} | {r['seller']}"
                    b2b_tiers.append({
                        "qty": r["start_qty"],
                        "price": r["price"],
                        "desc": desc
                    })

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
            self.ensure_valid_window()
            os.makedirs("logs/errors", exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"logs/errors/{asin}_{error_type}_{ts}.png"
            self.driver.save_screenshot(filename)
            logger.info(f"Saved error screenshot to: {filename}")
            return os.path.abspath(filename)
        except Exception as e:
            logger.error(f"Failed to capture screenshot: {e}")
            return ""
