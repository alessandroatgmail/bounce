from django.db import migrations


def update_templates(apps, schema_editor):
    EmailTemplate = apps.get_model('post_office', 'EmailTemplate')

    EmailTemplate.objects.filter(
        name='free_festival_partner_added_email', language='',
    ).update(
        description=(
            'Sent when a student booking a free-choice festival names '
            'this already-active user as their partner for one or more '
            'child events — one email covering every event they were '
            'paired on, not one per event. '
            'Available context: first_name, booker_name, festival_id, '
            'festival_name, events (list of {name, role}), url.'
        ),
        content=(
            'Hi {{first_name}},\n\n'
            '{{booker_name}} named you as their dance partner at '
            '{{festival_name}} for the following event(s):\n\n'
            '{% for item in events %}'
            '- {{item.name}}{% if item.role %} (as {{item.role}}){% endif %}\n'
            '{% endfor %}\n'
            'Check your bookings in your personal area: {{url}}\n\n'
            'Thank you,\nBounce Swing Lovers'
        ),
        html_content=(
            '<p>Hi <strong>{{first_name}}</strong>,</p>'
            '<p>{{booker_name}} named you as their dance partner at '
            '<strong>{{festival_name}}</strong> for the following event(s):</p>'
            '<ul>{% for item in events %}'
            '<li>{{item.name}}{% if item.role %} (as {{item.role}}){% endif %}</li>'
            '{% endfor %}</ul>'
            '<p><a href="{{url}}">Check your bookings</a> in your personal area.</p>'
            '<p>Thank you,<br>Bounce Swing Lovers</p>'
        ),
    )

    EmailTemplate.objects.filter(
        name='free_festival_partner_added_email', language='it',
    ).update(
        content=(
            'Ciao {{first_name}},\n\n'
            '{{booker_name}} ti ha indicato come suo partner di ballo a '
            '{{festival_name}} per i seguenti eventi:\n\n'
            '{% for item in events %}'
            '- {{item.name}}{% if item.role %} (come {{item.role}}){% endif %}\n'
            '{% endfor %}\n'
            'Controlla le tue prenotazioni nella tua area personale: {{url}}\n\n'
            'Grazie,\nBounce Swing Lovers'
        ),
        html_content=(
            '<p>Ciao <strong>{{first_name}}</strong>,</p>'
            '<p>{{booker_name}} ti ha indicato come suo partner di ballo a '
            '<strong>{{festival_name}}</strong> per i seguenti eventi:</p>'
            '<ul>{% for item in events %}'
            '<li>{{item.name}}{% if item.role %} (come {{item.role}}){% endif %}</li>'
            '{% endfor %}</ul>'
            '<p><a href="{{url}}">Controlla le tue prenotazioni</a> nella tua area personale.</p>'
            '<p>Grazie,<br>Bounce Swing Lovers</p>'
        ),
    )

    EmailTemplate.objects.filter(
        name='free_festival_partner_added_email', language='en',
    ).update(
        content=(
            'Hi {{first_name}},\n\n'
            '{{booker_name}} named you as their dance partner at '
            '{{festival_name}} for the following event(s):\n\n'
            '{% for item in events %}'
            '- {{item.name}}{% if item.role %} (as {{item.role}}){% endif %}\n'
            '{% endfor %}\n'
            'Check your bookings in your personal area: {{url}}\n\n'
            'Thank you,\nBounce Swing Lovers'
        ),
        html_content=(
            '<p>Hi <strong>{{first_name}}</strong>,</p>'
            '<p>{{booker_name}} named you as their dance partner at '
            '<strong>{{festival_name}}</strong> for the following event(s):</p>'
            '<ul>{% for item in events %}'
            '<li>{{item.name}}{% if item.role %} (as {{item.role}}){% endif %}</li>'
            '{% endfor %}</ul>'
            '<p><a href="{{url}}">Check your bookings</a> in your personal area.</p>'
            '<p>Thank you,<br>Bounce Swing Lovers</p>'
        ),
    )


def revert_templates(apps, schema_editor):
    EmailTemplate = apps.get_model('post_office', 'EmailTemplate')

    EmailTemplate.objects.filter(
        name='free_festival_partner_added_email', language='',
    ).update(
        description=(
            'Sent when a student booking a free-choice festival names '
            'this already-active user as their partner for one or more '
            'child events — one email covering every event they were '
            'paired on, not one per event. '
            'Available context: first_name, booker_name, '
            'events (list of {name, role}), url.'
        ),
        content=(
            'Hi {{first_name}},\n\n'
            '{{booker_name}} named you as their dance partner for the '
            'following event(s):\n\n'
            '{% for item in events %}'
            '- {{item.name}}{% if item.role %} (as {{item.role}}){% endif %}\n'
            '{% endfor %}\n'
            'Check your bookings in your personal area: {{url}}\n\n'
            'Thank you,\nBounce Swing Lovers'
        ),
        html_content=(
            '<p>Hi <strong>{{first_name}}</strong>,</p>'
            '<p>{{booker_name}} named you as their dance partner for the '
            'following event(s):</p>'
            '<ul>{% for item in events %}'
            '<li>{{item.name}}{% if item.role %} (as {{item.role}}){% endif %}</li>'
            '{% endfor %}</ul>'
            '<p><a href="{{url}}">Check your bookings</a> in your personal area.</p>'
            '<p>Thank you,<br>Bounce Swing Lovers</p>'
        ),
    )

    EmailTemplate.objects.filter(
        name='free_festival_partner_added_email', language='it',
    ).update(
        content=(
            'Ciao {{first_name}},\n\n'
            '{{booker_name}} ti ha indicato come suo partner di ballo per '
            'i seguenti eventi:\n\n'
            '{% for item in events %}'
            '- {{item.name}}{% if item.role %} (come {{item.role}}){% endif %}\n'
            '{% endfor %}\n'
            'Controlla le tue prenotazioni nella tua area personale: {{url}}\n\n'
            'Grazie,\nBounce Swing Lovers'
        ),
        html_content=(
            '<p>Ciao <strong>{{first_name}}</strong>,</p>'
            '<p>{{booker_name}} ti ha indicato come suo partner di ballo per '
            'i seguenti eventi:</p>'
            '<ul>{% for item in events %}'
            '<li>{{item.name}}{% if item.role %} (come {{item.role}}){% endif %}</li>'
            '{% endfor %}</ul>'
            '<p><a href="{{url}}">Controlla le tue prenotazioni</a> nella tua area personale.</p>'
            '<p>Grazie,<br>Bounce Swing Lovers</p>'
        ),
    )

    EmailTemplate.objects.filter(
        name='free_festival_partner_added_email', language='en',
    ).update(
        content=(
            'Hi {{first_name}},\n\n'
            '{{booker_name}} named you as their dance partner for the '
            'following event(s):\n\n'
            '{% for item in events %}'
            '- {{item.name}}{% if item.role %} (as {{item.role}}){% endif %}\n'
            '{% endfor %}\n'
            'Check your bookings in your personal area: {{url}}\n\n'
            'Thank you,\nBounce Swing Lovers'
        ),
        html_content=(
            '<p>Hi <strong>{{first_name}}</strong>,</p>'
            '<p>{{booker_name}} named you as their dance partner for the '
            'following event(s):</p>'
            '<ul>{% for item in events %}'
            '<li>{{item.name}}{% if item.role %} (as {{item.role}}){% endif %}</li>'
            '{% endfor %}</ul>'
            '<p><a href="{{url}}">Check your bookings</a> in your personal area.</p>'
            '<p>Thank you,<br>Bounce Swing Lovers</p>'
        ),
    )


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0051_alter_booking_status'),
    ]

    operations = [
        migrations.RunPython(update_templates, revert_templates),
    ]
