from apps.home.models import *
from django.conf import settings


def local_qa_assets(request):
    return {'local_qa_assets': getattr(settings, 'LOCAL_QA_ASSETS_ENABLED', False)}

def get_users_active(request):
    users = User.objects.filter(is_active=True).exclude(id = request.user.id).order_by('username')
    return {"users_active": users}
