import logging
import os

import requests
from gologin import GoLogin
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.remote.webdriver import WebDriver as RemoteWebDriver
from webdriver_manager.chrome import ChromeDriverManager

from config.settings import settings


logger = logging.getLogger("bot.browser")


class GoLoginSession:
    """Launch a GoLogin profile through the official GoLogin API."""

    def __init__(self):
        self.token = settings.GOLOGIN_API_KEY
        self.profile_id = settings.GOLOGIN_PROFILE_ID
        self.gl = None
        self.service = None
        self.driver = None

    @staticmethod
    def _configure_loopback_proxy_bypass():
        for key in ("NO_PROXY", "no_proxy"):
            existing = os.environ.get(key, "")
            entries = [entry.strip() for entry in existing.split(",") if entry.strip()]
            for host in ("127.0.0.1", "localhost"):
                if host not in entries:
                    entries.append(host)
            os.environ[key] = ",".join(entries)

    def start(self) -> webdriver.Chrome:
        self._configure_loopback_proxy_bypass()
        logger.info(f"Starting GoLogin API profile {self.profile_id}...")
        self.gl = GoLogin({"token": self.token, "profile_id": self.profile_id})
        try:
            debugger_address = self.gl.start()
            if not debugger_address:
                raise RuntimeError("GoLogin returned no debugger address")

            session = requests.Session()
            session.trust_env = False
            response = session.get(
                f"http://{debugger_address}/json/version", timeout=10
            )
            response.raise_for_status()
            browser_name = response.json().get("Browser", "")
            browser_version = browser_name.rsplit("/", 1)[-1]
            browser_major = browser_version.split(".", 1)[0]
            if not browser_major.isdigit():
                raise RuntimeError(f"Unrecognized GoLogin browser version: {browser_name}")

            logger.info(
                f"GoLogin browser {browser_version} ready at {debugger_address}"
            )
            driver_path = ChromeDriverManager(driver_version=browser_major).install()
            options = Options()
            options.add_experimental_option("debuggerAddress", debugger_address)
            self.service = Service(driver_path)
            self.service.start()
            self.driver = RemoteWebDriver(
                command_executor=f"http://127.0.0.1:{self.service.port}",
                options=options,
            )
            self.driver.set_page_load_timeout(60)
            logger.info("Selenium attached to the GoLogin browser session.")
            return self.driver
        except Exception as exc:
            logger.error(f"Failed to start GoLogin or attach Selenium: {exc}")
            self.stop()
            raise

    def stop(self):
        if self.driver:
            try:
                self.driver.quit()
            except Exception as exc:
                logger.warning(f"Error while closing Selenium: {exc}")
            finally:
                self.driver = None
        if self.service:
            try:
                self.service.stop()
            except Exception as exc:
                logger.warning(f"Error while stopping ChromeDriver: {exc}")
            finally:
                self.service = None
        if self.gl:
            try:
                self.gl.stop()
            except Exception as exc:
                logger.warning(f"Error while stopping GoLogin profile: {exc}")
            finally:
                self.gl = None
        logger.info("GoLogin API browser session stopped.")

    def __enter__(self) -> webdriver.Chrome:
        return self.start()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()
