import re
import base64
from typing import Optional
from Crypto.PublicKey import RSA
from Crypto.Cipher import PKCS1_v1_5

from app.logger import scraper_logger
from app.exceptions import CaptchaSolveException

WORD_TO_NUM = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20
}


def _replace_words_with_digits(text: str) -> str:
    """Replaces English number words with digits."""
    lowered = text.lower()
    for word, val in WORD_TO_NUM.items():
        lowered = re.sub(rf"\b{word}\b", str(val), lowered)
    return lowered


def solve_math_captcha(question: str) -> str:
    """
    Enterprise-grade math, positional, and digit CAPTCHA solver.
    Handles:
    - Standard digits: "5 + 3", "12 - 7", "4 * 6", "8 x 2"
    - Written words: "five plus three", "subtract 4 from 10"
    - Digit positions: "first digit in 8392", "second digit of 543", "last digit of 987"
    - Number lists: "first number in 12, 34, 56", "second number"
    - Whitespace and punctuation anomalies
    """
    try:
        if not question or not str(question).strip():
            raise CaptchaSolveException("Empty CAPTCHA question received from portal.")

        raw_question = str(question).strip()
        normalized = _replace_words_with_digits(raw_question)
        normalized_lower = normalized.lower()

        # Extract all signed integers and individual digits
        nums = list(map(int, re.findall(r"-?\d+", normalized)))
        digits = re.findall(r"\d", normalized)

        # 1. Addition
        if "+" in normalized or "plus" in normalized_lower or "add" in normalized_lower or "sum" in normalized_lower:
            if len(nums) >= 2:
                result = str(nums[0] + nums[1])
                scraper_logger.debug(f"Solved addition CAPTCHA '{raw_question}' -> {result}")
                return result

        # 2. Subtraction
        if "-" in normalized or "minus" in normalized_lower or "subtract" in normalized_lower or "difference" in normalized_lower:
            if len(nums) >= 2:
                result = str(nums[0] - nums[1])
                scraper_logger.debug(f"Solved subtraction CAPTCHA '{raw_question}' -> {result}")
                return result

        # 3. Multiplication
        if "*" in normalized or "x" in normalized_lower or "multiply" in normalized_lower or "times" in normalized_lower:
            if len(nums) >= 2:
                result = str(nums[0] * nums[1])
                scraper_logger.debug(f"Solved multiplication CAPTCHA '{raw_question}' -> {result}")
                return result

        # 4. Positional Digit Questions (e.g. "first digit in 8392")
        is_digit_query = "digit" in normalized_lower or (len(nums) == 1 and len(digits) > 1)
        if is_digit_query and digits:
            if "first" in normalized_lower or "1st" in normalized_lower:
                return digits[0]
            elif "second" in normalized_lower or "2nd" in normalized_lower:
                return digits[1] if len(digits) > 1 else digits[0]
            elif "third" in normalized_lower or "3rd" in normalized_lower:
                return digits[2] if len(digits) > 2 else digits[0]
            elif "fourth" in normalized_lower or "4th" in normalized_lower:
                return digits[3] if len(digits) > 3 else digits[0]
            elif "last" in normalized_lower:
                return digits[-1]

        # 5. Positional Number Questions (e.g. "second number in 12, 45, 99")
        if nums:
            if "first" in normalized_lower or "1st" in normalized_lower:
                return str(nums[0])
            elif "second" in normalized_lower or "2nd" in normalized_lower:
                return str(nums[1]) if len(nums) > 1 else str(nums[0])
            elif "third" in normalized_lower or "3rd" in normalized_lower:
                return str(nums[2]) if len(nums) > 2 else str(nums[0])
            elif "fourth" in normalized_lower or "4th" in normalized_lower:
                return str(nums[3]) if len(nums) > 3 else str(nums[0])
            elif "last" in normalized_lower:
                return str(nums[-1])
            return str(nums[0])

        raise CaptchaSolveException(f"Unrecognized CAPTCHA format: '{raw_question}'")

    except Exception as e:
        scraper_logger.error(f"Error solving CAPTCHA '{question}': {e}", exc_info=True)
        if isinstance(e, CaptchaSolveException):
            raise
        raise CaptchaSolveException(f"Failed to solve CAPTCHA '{question}': {str(e)}")


def rsa_encrypt(text: str, public_key_pem: str) -> str:
    """
    Encrypts string input using RSA PKCS#1 v1.5 padding and base64 encodes the output.
    Validates PEM format and cleans invalid headers.
    """
    try:
        clean_text = str(text).strip()
        clean_pem = str(public_key_pem).strip()

        if not clean_pem:
            raise ValueError("Public key PEM cannot be empty.")

        # Ensure PEM boundaries
        if not clean_pem.startswith("-----BEGIN"):
            clean_pem = f"-----BEGIN PUBLIC KEY-----\n{clean_pem}\n-----END PUBLIC KEY-----"

        key = RSA.import_key(clean_pem)
        cipher = PKCS1_v1_5.new(key)
        encrypted_bytes = cipher.encrypt(clean_text.encode("utf-8"))
        return base64.b64encode(encrypted_bytes).decode("utf-8")

    except Exception as e:
        scraper_logger.error(f"RSA Encryption failed for input: {e}", exc_info=True)
        raise CaptchaSolveException(f"RSA encryption failed: {str(e)}")
