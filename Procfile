release: python manage.py migrate && python manage.py createcachetable
web: gunicorn sda_judges.wsgi --log-file -
