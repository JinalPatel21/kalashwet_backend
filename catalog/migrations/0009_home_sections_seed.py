from django.db import migrations

# Starts the new home tables with exactly what the website showed before,
# so nothing changes for visitors until staff edit it in Central Admin.
SECTIONS = [
    ('promises', 'The Kalashwet promise', ''),
    ('occasions', 'Shop by occasion', 'The right piece for every moment of your day'),
    ('diamond_cuts', 'Shop by diamond shape', 'Pick the shape you love, we will show every design made with it'),
    ('collections', 'Our collections', 'Each one designed around a feeling'),
    ('featured', 'Handpicked for you', 'Our most-loved designs right now'),
    ('difference', 'The Kalashwet difference', 'Thoughtful design, precision craft, trusted quality'),
    ('gifts', 'Gifts by budget', 'Every piece comes gift-boxed with its certificate'),
    ('videos', 'See it sparkle', 'Our designs, from every angle'),
    ('founder', 'The story behind Kalashwet', ''),
    ('insights', 'From our studio', 'How we design, make and care for every piece'),
    ('instagram', 'Follow our story', 'Real moments, styled by Kalashwet'),
    ('faq', 'Questions, answered', "Can't find what you need? Our team replies on WhatsApp and phone, Monday to Saturday."),
]
PROMISES = [
    ('BIS hallmarked', 'Certified gold purity'),
    ('Made in Surat', 'Crafted to order for you'),
    ('15-day returns', 'Unused, with certificate'),
    ('Lifetime exchange', '100% exchange value'),
]
OCCASIONS = [
    ('For Everyday', 'Light pieces under ₹25,000', '/jewellery?max_price=25000&t=Everyday Wear', '#f3e6dc', 'gpd-0041'),
    ('For Work', 'Studs that go with everything', '/jewellery?q=stud&t=Work Wear', '#e9e4dc', 'er-0019'),
    ('For Party', 'Halo designs that catch the light', '/jewellery?q=halo&t=Party Wear', '#efdfe2', 'gpd-0029'),
    ('For Wedding', 'Solitaires for the big yes', '/jewellery?q=solitaire&t=Wedding %26 Engagement', '#f1e7d3', '20-10002l'),
]
BUDGETS = [
    ('Under', '₹15,000', '/jewellery?max_price=15000'),
    ('Under', '₹30,000', '/jewellery?max_price=30000'),
    ('Under', '₹60,000', '/jewellery?max_price=60000'),
    ('Luxury', '₹60,000+', '/jewellery?min_price=60000'),
]


def seed(apps, schema_editor):
    HomeSection = apps.get_model('catalog', 'HomeSection')
    HomePromise = apps.get_model('catalog', 'HomePromise')
    HomeOccasion = apps.get_model('catalog', 'HomeOccasion')
    HomeBudget = apps.get_model('catalog', 'HomeBudget')
    Product = apps.get_model('catalog', 'Product')
    for order, (key, title, subtitle) in enumerate(SECTIONS, start=1):
        HomeSection.objects.get_or_create(key=key, defaults={'title': title, 'subtitle': subtitle, 'sort_order': order * 10})
    if not HomePromise.objects.exists():
        for order, (title, text) in enumerate(PROMISES, start=1):
            HomePromise.objects.create(title=title, text=text, sort_order=order)
    if not HomeOccasion.objects.exists():
        for order, (title, text, link, tint, slug) in enumerate(OCCASIONS, start=1):
            HomeOccasion.objects.create(title=title, text=text, link=link, tint=tint, sort_order=order, product=Product.objects.filter(slug=slug).first())
    if not HomeBudget.objects.exists():
        for order, (label, amount, link) in enumerate(BUDGETS, start=1):
            HomeBudget.objects.create(label=label, amount=amount, link=link, sort_order=order)


class Migration(migrations.Migration):
    dependencies = [('catalog', '0008_home_sections')]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
