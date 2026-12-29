from django.urls import path

from . import views
from . import dashboard_views


urlpatterns = [
    path("staff/dashboard/", dashboard_views.staff_dashboard, name="staff-dashboard"),
    path("staff/appointments/", dashboard_views.staff_appointments, name="staff-appointments"),
    path("staff/appointments/<int:appointment_id>/", dashboard_views.appointment_detail, name="appointment-detail"),
    path("staff/appointments/<int:appointment_id>/action/", dashboard_views.appointment_action, name="appointment-action"),
    path("owner/dashboard/", dashboard_views.owner_dashboard, name="owner-dashboard"),
    path("owner/appointments/", dashboard_views.owner_appointments, name="owner-appointments"),
    path("owner/appointments/<int:appointment_id>/", dashboard_views.appointment_detail, name="owner-appointment-detail"),
    path("owner/appointments/<int:appointment_id>/action/", dashboard_views.appointment_action, name="owner-appointment-action"),
    path("staffs/", dashboard_views.staff_management, name="staff-management"),
    path("staffs/<int:staff_id>/", dashboard_views.staff_detail_edit, name="staff-detail"),
    path("staffs/<int:staff_id>/toggle/", dashboard_views.staff_toggle, name="staff-toggle"),
    path("services/", dashboard_views.service_management, name="service-management"),
    path("services/add/", dashboard_views.service_edit, name="service-add"),
    path("services/<int:service_id>/", dashboard_views.service_edit, name="service-edit"),
    path("services/<int:service_id>/toggle/", dashboard_views.service_toggle, name="service-toggle"),
    path("specialists/", dashboard_views.specialists_management, name="specialists-management"),
    path("offers-combos/", dashboard_views.offers_combos, name="offers-combos"),
    path("offers/<int:offer_id>/", dashboard_views.offer_edit, name="offer-edit"),
    path("offers/<int:offer_id>/toggle/", dashboard_views.offer_toggle, name="offer-toggle"),
    path("combos/<int:combo_id>/", dashboard_views.combo_edit, name="combo-edit"),
    path("combos/<int:combo_id>/toggle/", dashboard_views.combo_toggle, name="combo-toggle"),
    path("customers/", dashboard_views.customer_management, name="customer-management"),
    path("customers/<int:customer_id>/", dashboard_views.customer_detail, name="customer-detail"),
    path("payments/", dashboard_views.payments_management, name="payments-management"),
    path("payments/<int:payment_id>/", dashboard_views.payment_detail, name="payment-detail"),
    path("enquiries/", dashboard_views.enquiries_management, name="enquiries-management"),
    path("settings/", dashboard_views.salon_settings, name="salon-settings"),
    path("notifications/", dashboard_views.dashboard_notifications, name="dashboard-notifications"),
    path("profile/", dashboard_views.dashboard_profile, name="dashboard-profile"),
    path("password/", dashboard_views.dashboard_password, name="dashboard-password"),
    path("staff/me/", views.staff_me, name="staff-profile-own"),
    path("staff/", views.staff_collection, name="staff-create"),
    path("staff/<int:user_id>/convert/", views.staff_conversion, name="staff-convert-customer"),
    path("staff/<int:user_id>/active/", views.staff_active, name="staff-set-active"),
    path("staff/<int:user_id>/leave/", views.staff_leave, name="staff-set-leave"),
]
