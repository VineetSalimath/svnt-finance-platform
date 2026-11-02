from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('webapp', '0002_run_one_active_run_per_input_pair')]
    operations = [
        migrations.AlterModelOptions(name='run', options={
            'ordering': ['-started'],
            'permissions': [('access_reconciliation', 'Can access Bank reconciliation')]}),
    ]
