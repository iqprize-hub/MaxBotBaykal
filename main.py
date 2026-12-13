"""Точка входа для Dockerfile: python main.py [--mode polling|webhook]."""

from bot_app.__main__ import main

if __name__ == "__main__":
    main()
