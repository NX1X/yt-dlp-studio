"""
YT-DLP Studio Launcher

Main entry point for the application.

Usage:
    python launcher.py
"""

import sys
from pathlib import Path

# Add src directory to path
src_path = Path(__file__).parent / "src"
sys.path.insert(0, str(src_path))

from src.app import App
from src.utils.crash_handler import install_crash_handler
from src.utils.logger import get_logger, setup_logging
from src.utils.process_exit import exit_process

logger = get_logger()


def main():
    """
    Main entry point.

    Creates and runs the application.
    """
    # Importing app modules writes nothing. The log file starts here.
    setup_logging()
    install_crash_handler()

    try:
        # Create app
        app = App()

        # Run and get exit code
        exit_code = app.run()

        logger.info(f"Application exited with code {exit_code}")
        exit_process(exit_code)

    except Exception as e:
        logger.critical(f"Fatal error: {e}", exc_info=True)
        print(f"FATAL ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
