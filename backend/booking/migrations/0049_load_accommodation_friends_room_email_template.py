from django.db import migrations


def create_templates(apps, schema_editor):
    EmailTemplate = apps.get_model('post_office', 'EmailTemplate')

    base, _ = EmailTemplate.objects.get_or_create(
        name='accommodation_friends_room_added_email',
        language='',
        default_template=None,
        defaults={
            'description': (
                'Sent to each roommate named on a "friends" accommodation '
                'room booking, letting them know who added them and for '
                'which event. Available context: first_name, booker_name, '
                'event_name, url.'
            ),
            'subject': 'Bounce Swing Lovers – you were added to a room',
            'content': (
                'Hi {{first_name}},\n\n'
                '{{booker_name}} added you to their accommodation room for '
                '{{event_name}}.\n\n'
                'Check your registrations in your personal area: {{url}}\n\n'
                'Thank you,\nBounce Swing Lovers'
            ),
            'html_content': (
                '<p>Hi <strong>{{first_name}}</strong>,</p>'
                '<p>{{booker_name}} added you to their accommodation room '
                'for {{event_name}}.</p>'
                '<p><a href="{{url}}">Check your registrations</a> in your '
                'personal area.</p>'
                '<p>Thank you,<br>Bounce Swing Lovers</p>'
            ),
        }
    )

    EmailTemplate.objects.get_or_create(
        name='accommodation_friends_room_added_email',
        language='it',
        default_template=base,
        defaults={
            'subject': 'Bounce Swing Lovers – sei stato aggiunto a una stanza',
            'content': (
                'Ciao {{first_name}},\n\n'
                '{{booker_name}} ti ha aggiunto alla sua stanza per '
                '{{event_name}}.\n\n'
                'Controlla le tue iscrizioni nella tua area personale: '
                '{{url}}\n\n'
                'Grazie,\nBounce Swing Lovers'
            ),
            'html_content': (
                '<p>Ciao <strong>{{first_name}}</strong>,</p>'
                '<p>{{booker_name}} ti ha aggiunto alla sua stanza per '
                '{{event_name}}.</p>'
                '<p><a href="{{url}}">Controlla le tue iscrizioni</a> nella '
                'tua area personale.</p>'
                '<p>Grazie,<br>Bounce Swing Lovers</p>'
            ),
        }
    )

    EmailTemplate.objects.get_or_create(
        name='accommodation_friends_room_added_email',
        language='en',
        default_template=base,
        defaults={
            'subject': 'Bounce Swing Lovers – you were added to a room',
            'content': (
                'Hi {{first_name}},\n\n'
                '{{booker_name}} added you to their accommodation room for '
                '{{event_name}}.\n\n'
                'Check your registrations in your personal area: {{url}}\n\n'
                'Thank you,\nBounce Swing Lovers'
            ),
            'html_content': (
                '<p>Hi <strong>{{first_name}}</strong>,</p>'
                '<p>{{booker_name}} added you to their accommodation room '
                'for {{event_name}}.</p>'
                '<p><a href="{{url}}">Check your registrations</a> in your '
                'personal area.</p>'
                '<p>Thank you,<br>Bounce Swing Lovers</p>'
            ),
        }
    )


def delete_templates(apps, schema_editor):
    EmailTemplate = apps.get_model('post_office', 'EmailTemplate')
    EmailTemplate.objects.filter(name='accommodation_friends_room_added_email').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0048_tshirtcollection'),
    ]

    operations = [
        migrations.RunPython(create_templates, delete_templates),
    ]
