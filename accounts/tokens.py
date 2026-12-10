from django.contrib.auth.tokens import PasswordResetTokenGenerator


class AccountVerificationTokenGenerator(PasswordResetTokenGenerator):
    """
    Generates a secure cryptographic one-time token for account email verification.
    The hash includes user pk, timestamp, email, and status flags so the token expires
    after PASSWORD_RESET_TIMEOUT (24h) and is invalidated immediately upon verification
    or email address change.
    """
    def _make_hash_value(self, user, timestamp):
        return f"{user.pk}{timestamp}{user.email}{user.is_verified}{user.is_active}"


account_verification_token = AccountVerificationTokenGenerator()
