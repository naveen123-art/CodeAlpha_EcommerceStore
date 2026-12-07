# CodeAlpha Ecommerce Store

A Django ecommerce project with product browsing, product details, user registration and login, a shopping cart, account details, and order processing.

## Run locally

1. Create and activate a Python virtual environment.
2. Install dependencies with `pip install -r requirements.txt`.
3. Run `python manage.py migrate`.
4. Create an admin account with `python manage.py createsuperuser`.
5. Start the site with `python manage.py runserver`.
6. Open `http://127.0.0.1:8000/`.

Add products through the Django admin at `/admin/`.

The local database and admin account are not included in the GitHub repository. The checkout is for demonstration and is not connected to a real payment provider.