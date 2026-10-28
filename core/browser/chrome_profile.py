import logging
import os
import time
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager
from config.settings import settings

logger = logging.getLogger("bot.chrome_profile")

class ChromeProfileSession:
    """
    Class to automate standard local Chrome using the user's dedicated profile path.
    Does NOT terminate other Chrome processes, allowing parallel usage with personal Chrome.
    Never deletes Chrome lock files; doing so can corrupt an active profile.
    """
    def __init__(self):
        self.profile_path = settings.CHROME_PROFILE_PATH
        self.driver = None

    def start(self) -> webdriver.Chrome:
        logger.info("Initializing Chrome profile session...")
        chrome_options = Options()

        # Use a dedicated Selenium profile directory. Lock files are deliberately
        # left untouched so this class cannot damage a profile already in use.
        if self.profile_path:
            norm_path = os.path.normpath(self.profile_path)
            parent_dir, profile_dir = os.path.split(norm_path)

            chrome_options.add_argument(f"--user-data-dir={parent_dir}")
            chrome_options.add_argument(f"--profile-directory={profile_dir}")
            logger.info(f"Using standard Chrome Profile Dir: {parent_dir}, Profile: {profile_dir}")
        else:
            logger.info("No profile path configured. Starting a clean Chrome session.")

        # Optimization flags
        chrome_options.page_load_strategy = "eager"
        chrome_options.add_argument("--disable-gpu")
        chrome_options.add_argument("--no-sandbox")
        chrome_options.add_argument("--disable-dev-shm-usage")
        chrome_options.add_argument("--disable-extensions")
        chrome_options.add_argument("--no-first-run")
        chrome_options.add_argument("--restore-last-session=false")

        try:
            self.driver = webdriver.Chrome(options=chrome_options)
            self.driver.set_page_load_timeout(60)
            logger.info("Chrome profile session started successfully using standard profile.")
            return self.driver
        except Exception as e:
            logger.error(f"Failed to start Chrome session: {e}")
            self.stop()
            raise

    def stop(self):
        if self.driver:
            try:
                self.driver.quit()
            except Exception as e:
                logger.warning(f"Error while quitting Chrome: {e}")
            finally:
                self.driver = None
        logger.info("Chrome profile session stopped.")

    def __enter__(self) -> webdriver.Chrome:
        return self.start()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()
