from app.plugins import PluginBase, Menu, MountPoint
from app.models import Setting
from django.utils.translation import gettext as _
from django.shortcuts import render
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django import forms
from smtplib import SMTPAuthenticationError, SMTPConnectError, SMTPDataError
from . import email
from . import config
from . import maillog

class ConfigurationForm(forms.Form):
    notification_app_name = forms.CharField(
        label='App name',
        max_length=100,
        required=True,
    )
    smtp_to_address = forms.EmailField(
        label='Send Notification to Address',
        max_length=100,
        required=True
    )
    smtp_from_address = forms.EmailField(
        label='From Address',
        max_length=100,
        required=True
    )
    smtp_server = forms.CharField(
        label='SMTP Server',
        max_length=100,
        required=True
    )
    smtp_port = forms.IntegerField(
        label='Port',
        required=True
    )
    smtp_username = forms.CharField(
        label='Username',
        max_length=100,
        required=True
    )
    smtp_password = forms.CharField(
        label='Password',
        max_length=100,
        required=True
    )
    smtp_use_tls = forms.BooleanField(
        label='Use Transport Layer Security (TLS)',
        required=False,
    )
    # HikeAndMap: an encrypted connection from the start (port 465), for servers such as smtp2go that offer it
    smtp_use_ssl = forms.BooleanField(
        label='Use SSL',
        required=False,
    )

    notify_task_completed = forms.BooleanField(
        label='Notify Task Completed',
        required=False,
    )
    notify_task_failed = forms.BooleanField(
        label='Notify Task Failed',
        required=False,
    )
    notify_task_removed = forms.BooleanField(
        label='Notify Task Removed',
        required=False,
    )
    # HikeAndMap: a short mail after every step of the run (its time and memory)
    notify_each_step = forms.BooleanField(
        label='Notify after every step',
        required=False,
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('smtp_use_tls') and cleaned.get('smtp_use_ssl'):
            raise forms.ValidationError("Tick TLS or SSL, not both: TLS for port 587 or 2525, SSL for port 465.")
        return cleaned

    def test_settings(self, request):
        subject = f'{self.cleaned_data["notification_app_name"]} - Testing Notification'
        try:
            mode = "SSL" if self.cleaned_data.get('smtp_use_ssl') else ("TLS" if self.cleaned_data.get('smtp_use_tls') else "no encryption")
            email.send(subject,
                       f'Hi, just testing if notification is working.\n\nSent through {self.cleaned_data.get("smtp_server")} '
                       f'port {self.cleaned_data.get("smtp_port")} ({mode}).',
                       self.cleaned_data)
            _log_test(subject, None)
            messages.success(request, f"Email sent successfully, check your inbox at {self.cleaned_data.get('smtp_to_address')}")
        except SMTPAuthenticationError as e:
            _log_test(subject, e)
            messages.error(request, 'Invalid SMTP username or password')
        except SMTPConnectError as e:
            _log_test(subject, e)
            messages.error(request, 'Could not connect to the SMTP server')
        except SMTPDataError as e:
            _log_test(subject, e)
            messages.error(request, 'Error sending email. Please try again later')
        except Exception as e:
            _log_test(subject, e)
            messages.error(request, f'An error occured: {e}')
    
    def save_settings(self):
        config.save(self.cleaned_data)
                    
def _log_test(subject, error):
    """HikeAndMap: the test mail in the mail log too."""
    try:
        if error is None:
            entry = maillog.add('', 'test', subject, status='sent')
            maillog.update(entry, attempts=1, sent=maillog.now())
        else:
            maillog.add('', 'test', subject, status='failed', error="%s: %s" % (error.__class__.__name__, str(error)))
    except Exception:
        pass


def _mail_log():
    """HikeAndMap: the mail log for the page, newest first."""
    try:
        return maillog.entries()
    except Exception:
        return []


class Plugin(PluginBase):
    def main_menu(self):
        return [Menu(_("Task Notification"), self.public_url(""), "fa fa-envelope fa-fw")]
    
    def include_css_files(self):
        return ['style.css']

    def app_mount_points(self):

        @login_required
        def index(request):
            if request.method == "POST":

                form = ConfigurationForm(request.POST)
                test_configuration = request.POST.get("test_configuration")
                if form.is_valid() and test_configuration:
                    form.test_settings(request)
                elif form.is_valid() and not test_configuration:
                    form.save_settings()
                    messages.success(request, "Notification settings applied successfully!")
            else:
                config_data = config.load()
                
                # notification_app_name initial value should be whatever is defined in the settings
                settings = Setting.objects.first()
                config_data['notification_app_name'] = config_data['notification_app_name'] or settings.app_name
                form = ConfigurationForm(initial=config_data)
            
            return render(request, self.template_path('index.html'), {'form' : form, 'title' : 'Task Notification',
                                                                      'mail_log': _mail_log()})
        
        return [
            MountPoint('$', index),
        ]