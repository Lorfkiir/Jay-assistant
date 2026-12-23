"""Печатает отпечаток домена для app/core/sources.py: python release/domain_hash.py example.com"""
import hashlib
import sys

for d in sys.argv[1:]:
    print(f'"{hashlib.sha256(d.lower().strip().encode()).hexdigest()[:20]}",  # домен не хранится')
