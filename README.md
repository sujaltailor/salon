# THE SALON

THE SALON is a salon website and appointment-booking application built with standard Django. Customers can explore the service menu, keep a guest booking selection, create and verify an account, request an appointment, manage their visits, submit payment details, and receive account notifications.

The project also provides Staff and Owner dashboards with role-isolated appointment views, Staff management, service and specialist management, offers and combos, customer privacy controls, payment verification, enquiries, salon settings, notifications, profile, and password management.

## Technology stack

- Python 3.12 or newer
- Django 6.1
- SQLite for initial development
- Pillow for uploaded images
- Django templates and static CSS; no Django REST Framework or frontend framework

## Project structure

```text
salon_project/   Django settings, URL configuration, and WSGI/ASGI entry points
accounts/        Custom user, account services, and customer account pages
catalog/         Services, specialties, offers, and combo packages
team/            Staff profiles, specialties, and weekly availability
appointments/    Booking, appointment history, payments, and customer booking pages
core/            Notifications, contact enquiries, salon settings, and public pages
templates/       Root-level Django templates, organized by app
static/          CSS and locally created image assets
media/           Uploaded profile, service, and payment images
manage.py
requirements.txt
```

## Environment setup

Create and activate a virtual environment (Windows PowerShell):

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Use `.env.example` as a reference for the required configuration keys. Django settings read configuration from the process environment; PowerShell can set values for the current session, for example:

```powershell
$env:DJANGO_SECRET_KEY = "your-private-development-secret"
$env:DJANGO_DEBUG = "True"
$env:DJANGO_ALLOWED_HOSTS = "127.0.0.1,localhost"
$env:DJANGO_EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
$env:DJANGO_EMAIL_HOST = "smtp.example.com"
$env:DJANGO_EMAIL_PORT = "587"
$env:DJANGO_EMAIL_HOST_USER = "your-smtp-user"
$env:DJANGO_EMAIL_HOST_PASSWORD = "your-private-smtp-password"
$env:DJANGO_EMAIL_USE_TLS = "True"
```

The development default uses Django's console email backend; configure SMTP settings to deliver verification, reset, and notification messages. Set `DJANGO_SITE_URL` to the externally reachable base URL when using emailed account links outside local development. The settings include a development-only fallback secret so a fresh local checkout can run. Set a private key through the environment for development and production deployments. Do not commit `.env`.

## Install dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## Database migrations

Create migrations when models change, and apply them:

```powershell
python manage.py makemigrations
python manage.py migrate
```

SQLite is configured as the initial database. Local database files are ignored by Git.

## Run the development server

```powershell
.\.venv\Scripts\python.exe manage.py runserver
```

The development server is available at <http://127.0.0.1:8000/>.

## Customer website

- `/` — home page and contact enquiry form
- `/services/` — searchable service menu, category filters, active offers, and packages
- `/appointments/cart/` — guest-capable service/package selection
- `/appointments/booking/` — customer-only specialist preference and schedule selection
- `/my-appointments/` — customer appointment history, status updates, cancellation, and payment details
- `/account/` — customer profile and account links
- `/notifications/` — customer appointment and payment notifications
- `/sign-in/` and `/register/` — customer account pages
- `/admin/` — Django admin for authorized administration

The cart is stored in the session and survives customer sign-in. Booking creation rechecks the selected service, schedule, specialist qualification, price, and availability through the existing appointment services.

Configure the salon's contact details, business hours, payment QR image, and social links in `SalonSettings`. The public site reads business contact information from those settings rather than embedding salon contact details in templates.

## Staff and Owner workspaces

Staff sign in through `/sign-in/` and are redirected to `/management/staff/dashboard/`. Owner accounts are redirected to `/management/owner/dashboard/`.

Staff can view and manage only appointments assigned to them. Owner/Admin users can use all management routes under `/management/` for appointments, services, Staff, specialists, offers and combos, customers, payments, enquiries, settings, notifications, profile, and password management. Customer accounts cannot access these routes.

## Backend endpoints and operations

`GET /auth/csrf/` supplies the CSRF token for session-authenticated API requests. JSON auth routes are under `/auth/`, staff management routes under `/management/`, and appointment scheduling/management routes under `/appointments/`. Customer-facing website forms use Django sessions, templates, and CSRF protection.

Create the initial verified Owner interactively (the password is prompted, not accepted as a command-line argument):

```powershell
python manage.py create_owner --username owner --email owner@example.com --mobile-number +911234567890
```

Appointment reminder notifications can be run by an external scheduler:

```powershell
python manage.py send_appointment_reminders --hours 24
```

Run the model, service, and customer website tests with:

```powershell
python manage.py test
```

After model changes, check for unapplied migration changes and apply forward-only migrations:

```powershell
python manage.py makemigrations --check --dry-run
python manage.py migrate
```
