from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth import (
    authenticate,
    get_user_model,
    login as auth_login,
    logout as auth_logout,
)
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .models import (
    CustomerAddress,
    CustomerProfile,
    Order,
    OrderItem,
    Product,
    SavedPaymentMethod,
)


User = get_user_model()


class RegisterForm(UserCreationForm):
    first_name = forms.CharField(max_length=150, required=True)
    last_name = forms.CharField(max_length=150, required=True)
    email = forms.EmailField(required=True)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email")

    def save(self, commit=True):
        user = super().save(commit=False)
        user.first_name = self.cleaned_data["first_name"]
        user.last_name = self.cleaned_data["last_name"]
        user.email = self.cleaned_data["email"]

        if commit:
            user.save()

        return user


def home(request):
    query = request.GET.get("q", "").strip()
    selected_category = request.GET.get("category", "").strip()

    products = Product.objects.filter(available=True)

    if query:
        products = products.filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(category__icontains=query)
        )

    if selected_category:
        products = products.filter(category=selected_category)

    products = products.order_by("-created_at")

    categories = (
        Product.objects.filter(available=True)
        .values_list("category", flat=True)
        .distinct()
        .order_by("category")
    )

    cart = request.session.get("cart", {})
    cart_count = sum(int(quantity) for quantity in cart.values())

    current_address = None
    if request.user.is_authenticated:
        profile = (
            CustomerProfile.objects
            .filter(user=request.user)
            .select_related("default_address")
            .first()
        )

        if profile and profile.default_address_id:
            current_address = profile.default_address
        else:
            current_address = CustomerAddress.objects.filter(
                user=request.user,
                is_default=True,
            ).first()

    return render(
        request,
        "store/home.html",
        {
            "products": products,
            "categories": categories,
            "query": query,
            "selected_category": selected_category,
            "cart_count": cart_count,
            "current_address": current_address,
        },
    )


def product_suggestions(request):
    query = request.GET.get("q", "").strip()

    if len(query) < 2:
        return JsonResponse({"suggestions": []})

    products = (
        Product.objects.filter(available=True)
        .filter(
            Q(name__icontains=query)
            | Q(category__icontains=query)
        )
        .order_by("name")[:8]
    )

    suggestions = [
        {
            "name": product.name,
            "category": product.category,
            "price": str(product.price),
            "url": reverse("product_detail", args=[product.id]),
        }
        for product in products
    ]

    return JsonResponse({"suggestions": suggestions})


def product_detail(request, product_id):
    product = get_object_or_404(
        Product,
        id=product_id,
        available=True,
    )
    return render(request, "store/product_detail.html", {"product": product})


@require_POST
def add_to_cart(request, product_id):
    product = get_object_or_404(
        Product,
        id=product_id,
        available=True,
    )

    cart = request.session.get("cart", {})
    product_id_string = str(product.id)
    current_quantity = int(cart.get(product_id_string, 0))
    added = current_quantity < product.stock

    if added:
        cart[product_id_string] = current_quantity + 1

    request.session["cart"] = cart
    request.session.modified = True

    cart_count = sum(int(quantity) for quantity in cart.values())

    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        message = (
            f"{product.name} added to your cart."
            if added
            else f"No more {product.name} available."
        )
        return JsonResponse({
            "success": added,
            "cart_count": cart_count,
            "message": message,
        })

    return redirect("home")


def cart_view(request):
    if request.method == "POST" and request.POST.get("action") == "apply_coupon":
        coupon_code = request.POST.get("coupon_code", "").strip().upper()

        if coupon_code == "WELCOME10":
            request.session["coupon_code"] = coupon_code
            messages.success(request, "Coupon applied: 10% off.")
        else:
            request.session.pop("coupon_code", None)
            messages.error(request, "That coupon code isn’t valid.")

        return redirect("cart")

    cart = request.session.get("cart", {})
    products = Product.objects.filter(
        id__in=cart.keys(),
        available=True,
    )

    items = []
    subtotal = Decimal("0.00")

    for product in products:
        quantity = min(int(cart.get(str(product.id), 0)), product.stock)

        if quantity <= 0:
            continue

        item_total = product.price * quantity
        subtotal += item_total

        items.append(
            {
                "product": product,
                "quantity": quantity,
                "item_total": item_total,
            }
        )

    coupon_code = request.session.get("coupon_code", "")
    discount = Decimal("0.00")

    if coupon_code == "WELCOME10":
        discount = (subtotal * Decimal("0.10")).quantize(Decimal("0.01"))

    total = subtotal - discount
    cart_count = sum(item["quantity"] for item in items)

    default_address = None
    if request.user.is_authenticated:
        profile = (
            CustomerProfile.objects
            .filter(user=request.user)
            .select_related("default_address")
            .first()
        )

        if profile and profile.default_address_id:
            default_address = profile.default_address
        else:
            default_address = CustomerAddress.objects.filter(
                user=request.user,
                is_default=True,
            ).first()

    return render(
        request,
        "store/cart.html",
        {
            "items": items,
            "subtotal": subtotal,
            "coupon_code": coupon_code,
            "discount": discount,
            "total": total,
            "cart_count": cart_count,
            "default_address": default_address,
        },
    )


@login_required(login_url="login")
@require_POST
def checkout(request):
    cart = request.session.get("cart", {})

    if not cart:
        messages.error(request, "Your cart is empty.")
        return redirect("cart")

    profile = (
        CustomerProfile.objects
        .filter(user=request.user)
        .select_related("default_address")
        .first()
    )

    if profile and profile.default_address_id:
        address = profile.default_address
    else:
        address = CustomerAddress.objects.filter(
            user=request.user,
            is_default=True,
        ).first()

    if not address:
        messages.error(
            request,
            "Add a delivery address and set it as your default address before ordering.",
        )
        return redirect("account")

    payment_methods = {
        "upi": "Demo checkout — UPI",
        "netbanking": "Demo checkout — Netbanking",
        "card": "Demo checkout — Card",
        "cod": "Cash on delivery",
    }
    payment_label = payment_methods.get(request.POST.get("payment_method"))

    if not payment_label:
        messages.error(request, "Choose a payment method.")
        return redirect("cart")

    order = None

    with transaction.atomic():
        products = list(
            Product.objects.select_for_update().filter(
                id__in=cart.keys(),
                available=True,
            )
        )

        if len(products) != len(cart):
            messages.error(
                request,
                "One or more cart products are no longer available. Please review your cart.",
            )
            return redirect("cart")

        order_items = []
        subtotal = Decimal("0.00")

        for product in products:
            quantity = int(cart.get(str(product.id), 0))

            if quantity < 1 or quantity > product.stock:
                messages.error(
                    request,
                    f"Please review the quantity for {product.name}.",
                )
                return redirect("cart")

            subtotal += product.price * quantity
            order_items.append((product, quantity))

        coupon_code = request.session.get("coupon_code", "")
        discount = Decimal("0.00")

        if coupon_code == "WELCOME10":
            discount = (subtotal * Decimal("0.10")).quantize(Decimal("0.01"))

        shipping_address = ", ".join(
            part
            for part in [
                address.recipient_name,
                address.address_line_1,
                address.address_line_2,
                address.city,
                address.state_or_region,
                address.postal_code,
                address.country,
                address.phone,
            ]
            if part
        )

        order = Order.objects.create(
            user=request.user,
            status="placed",
            total=subtotal - discount,
            shipping_address=shipping_address,
            payment_label=payment_label,
        )

        for product, quantity in order_items:
            OrderItem.objects.create(
                order=order,
                product=product,
                product_name=product.name,
                unit_price=product.price,
                quantity=quantity,
            )

            product.stock -= quantity
            product.save(update_fields=["stock"])

    request.session["cart"] = {}
    request.session.pop("coupon_code", None)
    request.session.modified = True

    messages.success(request, "Your order has been placed.")
    return redirect("order_confirmation", order_id=order.id)


@login_required(login_url="login")
def order_confirmation(request, order_id):
    order = get_object_or_404(
        Order.objects.prefetch_related("items"),
        id=order_id,
        user=request.user,
    )

    return render(
        request,
        "store/order_confirmation.html",
        {"order": order},
    )


@require_POST
def remove_from_cart(request, product_id):
    cart = request.session.get("cart", {})
    cart.pop(str(product_id), None)
    request.session["cart"] = cart
    request.session.modified = True
    return redirect("cart")


@require_POST
def update_cart_quantity(request, product_id):
    product = get_object_or_404(
        Product,
        id=product_id,
        available=True,
    )

    cart = request.session.get("cart", {})
    product_id_string = str(product.id)
    current_quantity = int(cart.get(product_id_string, 0))

    if current_quantity <= 0 or product.stock <= 0:
        cart.pop(product_id_string, None)
    else:
        current_quantity = min(current_quantity, product.stock)
        action = request.POST.get("action")

        if action == "increase" and current_quantity < product.stock:
            current_quantity += 1
        elif action == "decrease" and current_quantity > 1:
            current_quantity -= 1

        cart[product_id_string] = current_quantity

    request.session["cart"] = cart
    request.session.modified = True

    return redirect("cart")


@login_required(login_url="login")
def account_view(request):
    profile, _ = CustomerProfile.objects.get_or_create(user=request.user)

    # Copy the previously saved single address into the new address list.
    if (
        profile.address_line_1
        and not CustomerAddress.objects.filter(user=request.user).exists()
    ):
        old_address = CustomerAddress.objects.create(
            user=request.user,
            label="Home",
            recipient_name=request.user.get_full_name() or request.user.username,
            phone=profile.phone,
            address_line_1=profile.address_line_1,
            address_line_2=profile.address_line_2,
            city=profile.city,
            state_or_region=profile.state_or_region,
            postal_code=profile.postal_code,
            country=profile.country,
            is_default=True,
        )
        profile.default_address = old_address
        profile.save(update_fields=["default_address"])

    if request.method == "POST":
        action = request.POST.get("action", "save_profile")

        if action == "save_profile":
            request.user.first_name = request.POST.get("first_name", "").strip()
            request.user.last_name = request.POST.get("last_name", "").strip()
            request.user.email = request.POST.get("email", "").strip()
            request.user.save(update_fields=["first_name", "last_name", "email"])

            profile.phone = request.POST.get("phone", "").strip()

            # Keep compatibility with the original account form while it is
            # being replaced with the new address section.
            profile.address_line_1 = request.POST.get(
                "address_line_1",
                profile.address_line_1,
            ).strip()
            profile.address_line_2 = request.POST.get(
                "address_line_2",
                profile.address_line_2,
            ).strip()
            profile.city = request.POST.get("city", profile.city).strip()
            profile.state_or_region = request.POST.get(
                "state_or_region",
                profile.state_or_region,
            ).strip()
            profile.postal_code = request.POST.get(
                "postal_code",
                profile.postal_code,
            ).strip()
            profile.country = request.POST.get("country", profile.country).strip()
            profile.save()

            messages.success(request, "Your profile details have been saved.")

        elif action == "add_address":
            required_fields = [
                "address_line_1",
                "city",
                "postal_code",
                "country",
            ]
            if any(not request.POST.get(field, "").strip() for field in required_fields):
                messages.error(
                    request,
                    "Please fill in the address, city, postal code, and country.",
                )
                return redirect("account")

            address = CustomerAddress.objects.create(
                user=request.user,
                label=request.POST.get("label", "Home").strip() or "Home",
                recipient_name=(
                    request.POST.get("recipient_name", "").strip()
                    or request.user.get_full_name()
                    or request.user.username
                ),
                phone=request.POST.get("address_phone", "").strip(),
                address_line_1=request.POST.get("address_line_1", "").strip(),
                address_line_2=request.POST.get("address_line_2", "").strip(),
                city=request.POST.get("city", "").strip(),
                state_or_region=request.POST.get("state_or_region", "").strip(),
                postal_code=request.POST.get("postal_code", "").strip(),
                country=request.POST.get("country", "").strip(),
            )

            if (
                request.POST.get("make_default") == "on"
                or not profile.default_address_id
            ):
                CustomerAddress.objects.filter(user=request.user).update(
                    is_default=False
                )
                address.is_default = True
                address.save(update_fields=["is_default"])
                profile.default_address = address
                profile.save(update_fields=["default_address"])

            messages.success(request, "Your address has been added.")

        elif action == "edit_address":
            address = get_object_or_404(
                CustomerAddress,
                id=request.POST.get("address_id"),
                user=request.user,
            )

            required_fields = ["address_line_1", "city", "postal_code", "country"]
            if any(not request.POST.get(field, "").strip() for field in required_fields):
                messages.error(
                    request,
                    "Please fill in the address, city, postal code, and country.",
                )
                return redirect("account")

            address.label = request.POST.get("label", "Home").strip() or "Home"
            address.recipient_name = (
                request.POST.get("recipient_name", "").strip()
                or request.user.get_full_name()
                or request.user.username
            )
            address.phone = request.POST.get("address_phone", "").strip()
            address.address_line_1 = request.POST.get("address_line_1", "").strip()
            address.address_line_2 = request.POST.get("address_line_2", "").strip()
            address.city = request.POST.get("city", "").strip()
            address.state_or_region = request.POST.get("state_or_region", "").strip()
            address.postal_code = request.POST.get("postal_code", "").strip()
            address.country = request.POST.get("country", "").strip()
            address.save()

            if request.POST.get("make_default") == "on":
                CustomerAddress.objects.filter(user=request.user).update(
                    is_default=False
                )
                address.is_default = True
                address.save(update_fields=["is_default"])
                profile.default_address = address
                profile.save(update_fields=["default_address"])

            messages.success(request, "Your address has been updated.")

        elif action == "set_default_address":
            address = get_object_or_404(
                CustomerAddress,
                id=request.POST.get("address_id"),
                user=request.user,
            )
            CustomerAddress.objects.filter(user=request.user).update(is_default=False)
            address.is_default = True
            address.save(update_fields=["is_default"])
            profile.default_address = address
            profile.save(update_fields=["default_address"])
            messages.success(request, "Your current delivery address has been updated.")

        elif action == "delete_address":
            address = get_object_or_404(
                CustomerAddress,
                id=request.POST.get("address_id"),
                user=request.user,
            )
            was_default = profile.default_address_id == address.id
            address.delete()

            if was_default:
                replacement = CustomerAddress.objects.filter(
                    user=request.user
                ).first()
                if replacement:
                    replacement.is_default = True
                    replacement.save(update_fields=["is_default"])
                profile.default_address = replacement
                profile.save(update_fields=["default_address"])

            messages.success(request, "The address has been removed.")

        elif action == "add_payment":
            payment_type = request.POST.get("payment_type", "").strip()
            label = request.POST.get("payment_label", "").strip()
            last_four = "".join(
                character
                for character in request.POST.get("last_four", "")
                if character.isdigit()
            )[-4:]

            valid_types = {
                choice[0]
                for choice in SavedPaymentMethod.PAYMENT_TYPES
            }

            if not payment_type or payment_type not in valid_types or not label:
                messages.error(request, "Please enter a payment type and label.")
            elif payment_type == "card" and len(last_four) != 4:
                messages.error(
                    request,
                    "For a card, enter only its last four digits.",
                )
            else:
                SavedPaymentMethod.objects.create(
                    user=request.user,
                    payment_type=payment_type,
                    label=label,
                    last_four=last_four if payment_type == "card" else "",
                )
                messages.success(request, "Your payment label has been saved.")

        elif action == "delete_payment":
            payment = get_object_or_404(
                SavedPaymentMethod,
                id=request.POST.get("payment_id"),
                user=request.user,
            )
            payment.delete()
            messages.success(request, "The saved payment label has been removed.")

        return redirect("account")

    addresses = CustomerAddress.objects.filter(user=request.user).order_by(
        "-is_default",
        "-created_at",
    )
    payment_methods = SavedPaymentMethod.objects.filter(
        user=request.user
    ).order_by("-created_at")
    orders = (
        Order.objects.filter(user=request.user)
        .prefetch_related("items")
        .order_by("-created_at")
    )

    return render(
        request,
        "store/account.html",
        {
            "profile": profile,
            "addresses": addresses,
            "payment_methods": payment_methods,
            "orders": orders,
        },
    )


def register_view(request):
    if request.method == "POST":
        form = RegisterForm(request.POST)

        if form.is_valid():
            user = form.save()
            auth_login(request, user)
            messages.success(request, "Your account has been created.")
            return redirect("home")
    else:
        form = RegisterForm()

    return render(request, "store/register.html", {"form": form})


def login_view(request):
    error = ""

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")

        user = authenticate(request, username=username, password=password)

        if user is not None:
            auth_login(request, user)
            next_url = request.POST.get("next") or request.GET.get("next")

            if next_url and url_has_allowed_host_and_scheme(
                next_url,
                allowed_hosts={request.get_host()},
            ):
                return redirect(next_url)

            return redirect("home")

        error = "Username or password is incorrect."

    return render(request, "store/login.html", {"error": error})


@require_POST
def logout_view(request):
    auth_logout(request)
    return redirect("login")