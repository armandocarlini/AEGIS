"""Publish the Static Space (space/) to Hugging Face. Requires `hf auth login` beforehand.

Usage: python publish.py <user>/aegis-self-healing
"""
import sys

from huggingface_hub import HfApi

repo = sys.argv[1]
api = HfApi()
print("logged in as", api.whoami()["name"])
api.create_repo(repo, repo_type="space", space_sdk="static", exist_ok=True)
api.upload_folder(folder_path="space", repo_id=repo, repo_type="space", commit_message="AEGIS static space")
print(f"https://huggingface.co/spaces/{repo}")
