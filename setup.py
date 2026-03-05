from setuptools import setup, find_packages

setup(
    name="bamboohr-ranker",
    version="1.0.0",
    packages=find_packages(),
    install_requires=[
        "openai>=1.30.0",
        "httpx>=0.27.0",
        "click>=8.1.0",
        "python-dotenv>=1.0.0",
        "pdfplumber>=0.11.0",
        "pypdf>=4.0.0",
        "python-docx>=1.1.0",
    ],
    entry_points={
        "console_scripts": [
            "rank_all_jobs=bamboohr_ranker.cli:cli",
        ],
    },
    python_requires=">=3.11",
)
