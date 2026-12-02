import hashlib
import hmac
import secrets


def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token():
    return secrets.token_urlsafe(32)


def tokens_match(raw_token, stored_hash):
    return hmac.compare_digest(hash_token(raw_token), stored_hash)
