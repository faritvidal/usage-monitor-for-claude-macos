"""PyInstaller entry point for the macOS app bundle.

Importing the package's ``__main__`` module runs the application exactly
like ``python -m usage_monitor_for_claude``, and lets PyInstaller's
import analysis see every module the app needs.
"""
import usage_monitor_for_claude.__main__  # noqa: F401
