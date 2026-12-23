from rest_framework.throttling import UserRateThrottle


class UserIpRateThrottle(UserRateThrottle):
    """The public demo's per-user rate, counted per account and client address together: every
    visitor logs in as one of 3 shared accounts, so a per-account counter lets one script lock
    everyone out. Same `user` rate as UserRateThrottle."""

    def get_cache_key(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}
        ident = f"{request.user.pk}-{self.get_ident(request)}"
        return self.cache_format % {"scope": self.scope, "ident": ident}
