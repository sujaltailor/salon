from django.urls import path

from . import web_views


urlpatterns = [
    path("appointments/cart/", web_views.cart, name="booking-cart"),
    path(
        "appointments/cart/add/<int:service_id>/",
        web_views.add_service,
        name="booking-cart-add-service",
    ),
    path(
        "appointments/cart/remove/<int:service_id>/",
        web_views.remove_service,
        name="booking-cart-remove-service",
    ),
    path(
        "appointments/cart/add-package/<int:combo_id>/",
        web_views.add_combo,
        name="booking-cart-add-combo",
    ),
    path(
        "appointments/cart/remove-package/",
        web_views.remove_combo,
        name="booking-cart-remove-combo",
    ),
    path(
        "appointments/booking/",
        web_views.booking_preferences,
        name="booking-preferences",
    ),
    path(
        "appointments/booking/times/",
        web_views.find_booking_times,
        name="booking-find-times",
    ),
    path(
        "appointments/booking/review/",
        web_views.booking_review,
        name="booking-review",
    ),
    path(
        "appointments/booking/complete/<uuid:booking_id>/",
        web_views.booking_success,
        name="booking-success",
    ),
    path(
        "my-appointments/",
        web_views.my_appointments,
        name="appointment-list-own-page",
    ),
    path(
        "my-appointments/<int:appointment_id>/cancel/",
        web_views.customer_cancel,
        name="appointment-cancel-page",
    ),
    path(
        "my-appointments/<int:appointment_id>/payment/",
        web_views.customer_payment,
        name="appointment-payment-page",
    ),
    path(
        "notifications/",
        web_views.customer_notifications,
        name="customer-notifications",
    ),
    path(
        "notifications/<int:notification_id>/read/",
        web_views.mark_notification_read,
        name="customer-notification-read",
    ),
]
