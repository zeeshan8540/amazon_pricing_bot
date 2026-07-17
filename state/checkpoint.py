import os
import json
import logging
from datetime import datetime

logger = logging.getLogger("bot.checkpoint")

STATE_FILE = "state/run_state.json"

def init_run_id() -> str:
    """Generates a unique Run ID based on current timestamp."""
    return "r_" + datetime.now().strftime("%Y%m%d_%H%M%S")

def load_checkpoint() -> dict:
    """Loads the last run state from run_state.json."""
    if not os.path.exists(STATE_FILE):
        return {
            "run_id": "",
            "last_processed_row": 1,  # Header row is 1, data starts at 2
            "timestamp": ""
        }
    
    try:
        with open(STATE_FILE, "r") as f:
            state = json.load(f)
            logger.info(f"Loaded checkpoint. Last processed row: {state.get('last_processed_row')}")
            return state
    except Exception as e:
        logger.error(f"Failed to load checkpoint file: {e}")
        return {
            "run_id": "",
            "last_processed_row": 1,
            "timestamp": ""
        }

def save_checkpoint(run_id: str, last_processed_row: int):
    """Saves the current run state to run_state.json."""
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    state = {
        "run_id": run_id,
        "last_processed_row": last_processed_row,
        "timestamp": datetime.now().isoformat()
    }
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=4)
        logger.debug(f"Saved checkpoint: row {last_processed_row}")
    except Exception as e:
        logger.error(f"Failed to save checkpoint: {e}")
