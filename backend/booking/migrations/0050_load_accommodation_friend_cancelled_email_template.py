from django.db import migrations


def create_templates(apps, schema_editor):
    EmailTemplate = apps.get_model('post_office', 'EmailTemplate')

    base, _ = EmailTemplate.objects.get_or_create(
        name='accommodation_friend_cancelled_email',
        language='',
        default_template=None,
        defaults={
            'description': (
                'Sent to every remaining occupant of a "friends" '
                'accommodation room when one roommate\'s contribution gets '
                'cancelled for non-payment — admin will assign someone '
                'else to the freed bed. '
                'Available context: user, cancelled_name, event, extra_item.'
            ),
            'subject': 'Bounce Swing Lovers – a roommate did not complete payment',
            'content': (
                'Hi {{user.first_name}},\n\n'
                '{{cancelled_name}} did not complete payment in time for '
                'their registration for {{event.name}}, so they have been '
                'removed from your "{{extra_item.name}}" room.\n\n'
                'Our team will assign someone else to the free bed.\n\n'
                'Thank you,\nBounce Swing Lovers'
            ),
            'html_content': (
                '<p>Hi <strong>{{user.first_name}}</strong>,</p>'
                '<p>{{cancelled_name}} did not complete payment in time for '
                'their registration for {{event.name}}, so they have been '
                'removed from your "{{extra_item.name}}" room.</p>'
                '<p>Our team will assign someone else to the free bed.</p>'
                '<p>Thank you,<br>Bounce Swing Lovers</p>'
            ),
        }
    )

    EmailTemplate.objects.get_or_create(
        name='accommodation_friend_cancelled_email',
        language='it',
        default_template=base,
        defaults={
            'subject': 'Bounce Swing Lovers – un coinquilino non ha completato il pagamento',
            'content': (
                'Ciao {{user.first_name}},\n\n'
                '{{cancelled_name}} non ha completato il pagamento in tempo '
                'per la sua iscrizione a {{event.name}}, quindi è stato '
                'rimosso dalla tua stanza "{{extra_item.name}}".\n\n'
                'Il nostro team assegnerà qualcun altro al posto libero.\n\n'
                'Grazie,\nBounce Swing Lovers'
            ),
            'html_content': (
                '<p>Ciao <strong>{{user.first_name}}</strong>,</p>'
                '<p>{{cancelled_name}} non ha completato il pagamento in '
                'tempo per la sua iscrizione a {{event.name}}, quindi è '
                'stato rimosso dalla tua stanza "{{extra_item.name}}".</p>'
                '<p>Il nostro team assegnerà qualcun altro al posto '
                'libero.</p>'
                '<p>Grazie,<br>Bounce Swing Lovers</p>'
            ),
        }
    )

    EmailTemplate.objects.get_or_create(
        name='accommodation_friend_cancelled_email',
        language='en',
        default_template=base,
        defaults={
            'subject': 'Bounce Swing Lovers – a roommate did not complete payment',
            'content': (
                'Hi {{user.first_name}},\n\n'
                '{{cancelled_name}} did not complete payment in time for '
                'their registration for {{event.name}}, so they have been '
                'removed from your "{{extra_item.name}}" room.\n\n'
                'Our team will assign someone else to the free bed.\n\n'
                'Thank you,\nBounce Swing Lovers'
            ),
            'html_content': (
                '<p>Hi <strong>{{user.first_name}}</strong>,</p>'
                '<p>{{cancelled_name}} did not complete payment in time for '
                'their registration for {{event.name}}, so they have been '
                'removed from your "{{extra_item.name}}" room.</p>'
                '<p>Our team will assign someone else to the free bed.</p>'
                '<p>Thank you,<br>Bounce Swing Lovers</p>'
            ),
        }
    )


def delete_templates(apps, schema_editor):
    EmailTemplate = apps.get_model('post_office', 'EmailTemplate')
    EmailTemplate.objects.filter(name='accommodation_friend_cancelled_email').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('booking', '0049_load_accommodation_friends_room_email_template'),
    ]

    operations = [
        migrations.RunPython(create_templates, delete_templates),
    ]
