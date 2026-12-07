from django.contrib import admin
from django.urls import path

from store import views


urlpatterns = [
    path("", views.home, name="home"),
    path(
        "product-suggestions/",
        views.product_suggestions,
        name="product_suggestions",
    ),
    path("login/", views.login_view, name="login"),
    path("register/", views.register_view, name="register"),
    path("account/", views.account_view, name="account"),
    path("products/<int:product_id>/", views.product_detail, name="product_detail"),
    path("cart/", views.cart_view, name="cart"),
    path("cart/add/<int:product_id>/", views.add_to_cart, name="add_to_cart"),
    path("cart/remove/<int:product_id>/", views.remove_from_cart, name="remove_from_cart"),
    path(
        "cart/update/<int:product_id>/",
        views.update_cart_quantity,
        name="update_cart_quantity",
    ),
    path("checkout/", views.checkout, name="checkout"),
    path(
        "orders/<int:order_id>/confirmation/",
        views.order_confirmation,
        name="order_confirmation",
    ),
    path("admin/", admin.site.urls),
    path("logout/", views.logout_view, name="logout"),
]