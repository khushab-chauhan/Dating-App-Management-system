import logging
import os
from logging.handlers import RotatingFileHandler


def set_log_file_handler(name, filepath, filename, max_size=10 * 1024 * 1024, backup_count=5):
    
    logger = logging.getLogger(name)
    if not os.path.exists(filepath):
        os.makedirs(filepath)

    log_file_path = os.path.join(filepath, filename)

    # Use RotatingFileHandler to rotate logs when they reach max_size
    fileh = RotatingFileHandler(log_file_path, maxBytes=max_size, backupCount=backup_count)

    # Add a StreamHandler for console output
    streamh = logging.StreamHandler()

    # Remove old handlers if they exist
    for hdlr in logger.handlers[:]:  
        logger.removeHandler(hdlr)

    # Add handlers
    logger.addHandler(fileh)
    logger.addHandler(streamh)

    # Format for logging
    formatter = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )

    fileh.setFormatter(formatter)
    streamh.setFormatter(formatter)

    logger.setLevel(logging.INFO)
    return logger