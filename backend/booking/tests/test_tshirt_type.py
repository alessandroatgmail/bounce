"""
TShirtType — admin catalog of bookable t-shirts (size/gender/color). It's a
side-table extension of a specific ExtraItem row, the same pattern as
AccommodationType: the ExtraItem carries the billable price, TShirtType
carries the size/gender/color details. A plain ExtraItem (e.g. ACSI
Membership) has no TShirtType attached.
"""
import pytest
from django.db import IntegrityError

from booking.models import ExtraItem, TShirtType


@pytest.fixture
def extra_item(db):
    return ExtraItem.objects.create(
        name='Festival Tee', name_it='Maglietta Festival', name_en='Festival Tee', value=20,
    )


class TestTShirtType:
    def test_create_linked_to_extra_item(self, extra_item):
        tshirt_type = TShirtType.objects.create(
            extra_item=extra_item,
            size='M',
            gender='unisex',
            color='Black',
        )
        assert tshirt_type.extra_item_id == extra_item.id
        assert tshirt_type.size == 'M'
        assert tshirt_type.gender == 'unisex'
        assert tshirt_type.color == 'Black'

    def test_reverse_accessor_from_extra_item(self, extra_item):
        tshirt_type = TShirtType.objects.create(
            extra_item=extra_item, size='L', gender='M', color='White',
        )
        assert extra_item.tshirt_type == tshirt_type

    def test_plain_extra_item_has_no_tshirt_type(self, extra_item):
        with pytest.raises(ExtraItem.tshirt_type.RelatedObjectDoesNotExist):
            extra_item.tshirt_type

    def test_extra_item_can_only_back_one_tshirt_type(self, extra_item):
        TShirtType.objects.create(extra_item=extra_item, size='L', gender='M', color='White')
        with pytest.raises(IntegrityError):
            TShirtType.objects.create(extra_item=extra_item, size='S', gender='F', color='Pink')
