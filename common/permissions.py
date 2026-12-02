from rest_framework.permissions import BasePermission, SAFE_METHODS

from users.models import User


class IsAdmin(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(getattr(user, "is_authenticated", False) and not getattr(user, "is_guest", False) and user.role == User.Role.ADMIN)


class IsAdminOrCashier(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(getattr(user, "is_authenticated", False) and not getattr(user, "is_guest", False) and user.role in {User.Role.ADMIN, User.Role.CASHIER})


class IsKitchen(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(getattr(user, "is_authenticated", False) and not getattr(user, "is_guest", False) and user.role in {User.Role.ADMIN, User.Role.KITCHEN})


class IsStaff(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(getattr(user, "is_authenticated", False) and not getattr(user, "is_guest", False) and user.role in {User.Role.ADMIN, User.Role.CASHIER, User.Role.KITCHEN})


class IsCustomerAccount(BasePermission):
    def has_permission(self, request, view):
        user = request.user
        return bool(getattr(user, "is_authenticated", False) and not getattr(user, "is_guest", False) and user.role == User.Role.CUSTOMER)


class IsAdminOrReadOnly(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        return IsAdmin().has_permission(request, view)
