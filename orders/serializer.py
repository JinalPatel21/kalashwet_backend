from django.conf import settings
from rest_framework import serializers
from .models import JobCard, ManufacturingOrder, Order


class OrderSerializer(serializers.ModelSerializer):
    subtotal = serializers.IntegerField()
    discount = serializers.IntegerField()
    shipping = serializers.IntegerField()
    total = serializers.IntegerField()
    can_cancel = serializers.SerializerMethodField()
    razorpay_order_id = serializers.SerializerMethodField()
    razorpay_key_id = serializers.SerializerMethodField()

    def get_can_cancel(self, obj):
        return obj.status in (Order.Status.PENDING_PAYMENT, Order.Status.CONFIRMED) and not obj.razorpay_payment_id

    def get_razorpay_order_id(self, obj):
        if obj.status == Order.Status.PENDING_PAYMENT and obj.payment_method == 'razorpay':
            return obj.razorpay_order_id
        return ''

    def get_razorpay_key_id(self, obj):
        if obj.status == Order.Status.PENDING_PAYMENT and obj.payment_method == 'razorpay' and obj.razorpay_order_id:
            return settings.RAZORPAY_KEY_ID
        return ''

    class Meta:
        model = Order
        fields = [
            'id', 'number', 'status', 'source', 'status_history', 'created_at', 'updated_at', 'items',
            'subtotal', 'discount', 'coupon_code', 'shipping', 'total',
            'shipping_address', 'payment_method', 'can_cancel',
            'razorpay_order_id', 'razorpay_key_id',
        ]


class ManufacturingOrderSerializer(serializers.ModelSerializer):
    class Meta:
        model = ManufacturingOrder
        fields = '__all__'


class JobCardSerializer(serializers.ModelSerializer):
    id = serializers.SerializerMethodField()
    jobCardNumber = serializers.CharField(source='job_card_number')
    orderId = serializers.SerializerMethodField()
    orderNumber = serializers.CharField(source='order_number')
    currentStageIndex = serializers.IntegerField(source='current_stage_index')
    issuedAt = serializers.CharField(source='issued_at')
    createdAt = serializers.DateTimeField(source='created_at', read_only=True)

    class Meta:
        model = JobCard
        fields = ['id', 'jobCardNumber', 'orderId', 'orderNumber', 'status', 'currentStageIndex', 'stages', 'issuedAt', 'createdAt']

    def get_id(self, obj):
        return str(obj.pk)

    def get_orderId(self, obj):
        return str(obj.order_id) if obj.order_id else None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        return {**(instance.metadata or {}), **data}
