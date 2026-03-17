#!/bin/bash
set -e

CONDA_ENV="apply"

echo "Setting up Job Application Automation System..."

# Check if conda is available
if ! command -v conda &> /dev/null; then
    echo "ERROR: conda not found. Install Miniconda: https://docs.conda.io/en/latest/miniconda.html"
    exit 1
fi

# Create environment if it doesn't exist
if conda env list | grep -q "^${CONDA_ENV} "; then
    echo "Conda environment '${CONDA_ENV}' already exists — skipping creation"
else
    echo "Creating conda environment '${CONDA_ENV}' with Python 3.11..."
    conda create -n "${CONDA_ENV}" python=3.11 -y
fi

# Install Python packages
echo "Installing Python packages..."
conda run -n "${CONDA_ENV}" pip install -r requirements.txt

# Install Playwright browsers
echo "Installing Playwright Chromium browser..."
conda run -n "${CONDA_ENV}" playwright install chromium

# Create directory structure
mkdir -p resumes output logs

# Create placeholder for resumes
if [ ! -f resumes/.gitkeep ]; then
    touch resumes/.gitkeep
    echo "Created resumes/ directory — drop your PDF/DOCX resumes there"
fi

echo ""
echo "Setup complete!"
echo ""
echo "  Activate environment : conda activate ${CONDA_ENV}"
echo "  Run full pipeline    : python main.py"
echo "  Update companies only: python update_companies.py"
echo "  Re-run matching only : python match_resumes.py"
echo "  Export specific date : python export.py --date YYYY-MM-DD"
echo ""
echo "Configure your targets in config.yaml before first run."
