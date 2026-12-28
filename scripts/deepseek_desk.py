"""Start the same monthly dashboard and chat API with DeepSeek enabled."""

from scripts.serve_dashboard import main

if __name__ == "__main__":
    main(default_port=8876, planner="deepseek")
