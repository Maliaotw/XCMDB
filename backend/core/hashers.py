"""The public demo's password hasher.

The demo's accounts share one published password, and its host gives a tenth of a CPU, where
Django's default PBKDF2 (over a million rounds) makes every 試用 login wait about 5 seconds. Fewer
rounds protect nothing less here: the password is on the login page. Only DEMO_LITE uses it.
"""

from django.contrib.auth.hashers import PBKDF2PasswordHasher


class DemoPBKDF2PasswordHasher(PBKDF2PasswordHasher):
    algorithm = "pbkdf2_sha256_demo"
    iterations = 20_000
