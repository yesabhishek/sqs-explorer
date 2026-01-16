"""
Explorer Views

Views for managing AWS connections and visualizing SQS queues.
All data is stored in browser sessions.
"""

from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.contrib import messages
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_protect
import uuid
import json
from urllib.parse import unquote

from .services import create_sqs_service


def get_connections(request) -> dict:
    """Get all connections from session."""
    return request.session.get('connections', {})


def save_connections(request, connections: dict):
    """Save connections to session."""
    request.session['connections'] = connections
    request.session.modified = True


def get_connection(request, connection_id: str) -> dict | None:
    """Get a specific connection by ID."""
    connections = get_connections(request)
    return connections.get(connection_id)


def dashboard(request):
    """Main dashboard showing all connections and their queue summaries."""
    connections = get_connections(request)
    
    # Get summary for each connection
    connection_data = []
    total_queues = 0
    total_messages = 0
    total_dlqs = 0
    
    for conn_id, conn in connections.items():
        try:
            service = create_sqs_service(conn)
            summary = service.get_queues_summary()
            
            if summary['success']:
                conn_summary = summary['summary']
                connection_data.append({
                    'id': conn_id,
                    'name': conn.get('name', conn.get('region', 'Unknown')),
                    'region': conn.get('region'),
                    'status': 'connected',
                    'queues': summary['queues'][:5],  # First 5 queues for preview
                    'summary': conn_summary,
                })
                total_queues += conn_summary.get('total_queues', 0)
                total_messages += conn_summary.get('total_messages', 0)
                total_dlqs += conn_summary.get('dlq_count', 0)
            else:
                connection_data.append({
                    'id': conn_id,
                    'name': conn.get('name', conn.get('region', 'Unknown')),
                    'region': conn.get('region'),
                    'status': 'error',
                    'error': summary['message'],
                    'queues': [],
                    'summary': {},
                })
        except Exception as e:
            connection_data.append({
                'id': conn_id,
                'name': conn.get('name', conn.get('region', 'Unknown')),
                'region': conn.get('region'),
                'status': 'error',
                'error': str(e),
                'queues': [],
                'summary': {},
            })
    
    context = {
        'connections': connection_data,
        'total_connections': len(connections),
        'total_queues': total_queues,
        'total_messages': total_messages,
        'total_dlqs': total_dlqs,
    }
    
    return render(request, 'explorer/dashboard.html', context)


def add_connection(request):
    """Add a new AWS connection."""
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        access_key = request.POST.get('access_key', '').strip()
        secret_key = request.POST.get('secret_key', '').strip()
        region = request.POST.get('region', 'us-east-1').strip()
        
        # Validate inputs
        if not access_key or not secret_key:
            messages.error(request, 'Access Key and Secret Key are required.')
            return render(request, 'explorer/add_connection.html', {
                'regions': get_aws_regions(),
                'form_data': {'name': name, 'region': region}
            })
        
        # Test connection
        credentials = {
            'access_key': access_key,
            'secret_key': secret_key,
            'region': region,
        }
        
        service = create_sqs_service(credentials)
        result = service.validate_credentials()
        
        if not result['success']:
            messages.error(request, f'Connection failed: {result["message"]}')
            return render(request, 'explorer/add_connection.html', {
                'regions': get_aws_regions(),
                'form_data': {'name': name, 'region': region}
            })
        
        # Save connection
        connections = get_connections(request)
        connection_id = str(uuid.uuid4())[:8]
        
        connections[connection_id] = {
            'name': name or f'{region} Connection',
            'access_key': access_key,
            'secret_key': secret_key,
            'region': region,
        }
        
        save_connections(request, connections)
        messages.success(request, f'Successfully connected to AWS SQS in {region}')
        
        return redirect('dashboard')
    
    return render(request, 'explorer/add_connection.html', {
        'regions': get_aws_regions(),
    })


@require_http_methods(["POST"])
def remove_connection(request, connection_id):
    """Remove an AWS connection."""
    connections = get_connections(request)
    
    if connection_id in connections:
        conn_name = connections[connection_id].get('name', 'Connection')
        del connections[connection_id]
        save_connections(request, connections)
        messages.success(request, f'{conn_name} has been removed.')
    else:
        messages.error(request, 'Connection not found.')
    
    return redirect('dashboard')


def queue_list(request, connection_id):
    """List all queues for a connection."""
    connection = get_connection(request, connection_id)
    
    if not connection:
        messages.error(request, 'Connection not found.')
        return redirect('dashboard')
    
    service = create_sqs_service(connection)
    result = service.get_queues_summary()
    
    if not result['success']:
        messages.error(request, f'Error fetching queues: {result["message"]}')
        return redirect('dashboard')
    
    # Separate DLQs and regular queues
    regular_queues = [q for q in result['queues'] if not q.get('is_dlq')]
    dlq_queues = [q for q in result['queues'] if q.get('is_dlq')]
    
    context = {
        'connection_id': connection_id,
        'connection': connection,
        'queues': regular_queues,
        'dlq_queues': dlq_queues,
        'summary': result['summary'],
    }
    
    return render(request, 'explorer/queue_list.html', context)


def queue_details(request, connection_id, queue_url_encoded):
    """View details of a specific queue."""
    connection = get_connection(request, connection_id)
    
    if not connection:
        messages.error(request, 'Connection not found.')
        return redirect('dashboard')
    
    queue_url = unquote(queue_url_encoded)
    service = create_sqs_service(connection)
    
    # Get queue details
    details = service.get_queue_details(queue_url)
    
    if not details['success']:
        messages.error(request, f'Error fetching queue: {details["message"]}')
        return redirect('queue_list', connection_id=connection_id)
    
    # Get messages
    messages_result = service.peek_messages(queue_url, max_messages=10)
    
    # Get DLQ info
    dlq_info = service.get_dlq_for_queue(queue_url)
    
    context = {
        'connection_id': connection_id,
        'connection': connection,
        'queue': details,
        'sqs_messages': messages_result.get('messages', []),
        'dlq_info': dlq_info,
    }
    
    return render(request, 'explorer/queue_details.html', context)


@require_http_methods(["POST"])
def refresh_queue(request, connection_id, queue_url_encoded):
    """AJAX endpoint to refresh queue data."""
    connection = get_connection(request, connection_id)
    
    if not connection:
        return JsonResponse({'success': False, 'error': 'Connection not found'}, status=404)
    
    queue_url = unquote(queue_url_encoded)
    service = create_sqs_service(connection)
    
    # Get updated details
    details = service.get_queue_details(queue_url)
    
    if not details['success']:
        return JsonResponse({'success': False, 'error': details['message']}, status=400)
    
    # Get messages
    messages_result = service.peek_messages(queue_url, max_messages=10)
    
    return JsonResponse({
        'success': True,
        'queue': details,
        'messages': messages_result.get('messages', []),
    })


@require_http_methods(["POST"])
def load_more_messages(request, connection_id):
    """AJAX endpoint to load more messages for pagination."""
    connection = get_connection(request, connection_id)
    
    if not connection:
        return JsonResponse({'success': False, 'error': 'Connection not found'}, status=404)
    
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)
    
    queue_url = data.get('queue_url')
    seen_message_ids = set(data.get('seen_message_ids', []))
    
    if not queue_url:
        return JsonResponse({'success': False, 'error': 'Queue URL is required'}, status=400)
    
    service = create_sqs_service(connection)
    
    # Try to fetch messages multiple times to get new ones
    all_new_messages = []
    attempts = 0
    max_attempts = 3  # Try up to 3 batches to find new messages
    
    while len(all_new_messages) < 10 and attempts < max_attempts:
        result = service.peek_messages(queue_url, max_messages=10)
        
        if not result.get('success'):
            break
        
        for msg in result.get('messages', []):
            if msg.get('message_id') not in seen_message_ids:
                all_new_messages.append(msg)
                seen_message_ids.add(msg.get('message_id'))
        
        attempts += 1
        
        # If no messages at all, stop trying
        if not result.get('messages'):
            break
    
    return JsonResponse({
        'success': True,
        'messages': all_new_messages,
        'new_count': len(all_new_messages),
    })


def test_connection(request):
    """AJAX endpoint to test a connection without saving."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required'}, status=405)
    
    # Check content type to determine how to read the data
    content_type = request.content_type
    
    if content_type == 'application/json':
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({'success': False, 'message': 'Invalid JSON'}, status=400)
    else:
        # FormData or form-urlencoded
        data = {
            'access_key': request.POST.get('access_key'),
            'secret_key': request.POST.get('secret_key'),
            'region': request.POST.get('region', 'us-east-1'),
        }
    
    credentials = {
        'access_key': data.get('access_key', ''),
        'secret_key': data.get('secret_key', ''),
        'region': data.get('region', 'us-east-1'),
    }
    
    service = create_sqs_service(credentials)
    result = service.validate_credentials()
    
    return JsonResponse(result)


def playground(request, connection_id):
    """Playground page for sending and polling messages."""
    connection = get_connection(request, connection_id)
    
    if not connection:
        messages.error(request, 'Connection not found.')
        return redirect('dashboard')
    
    service = create_sqs_service(connection)
    result = service.list_queues()
    
    queues = []
    if result['success']:
        for queue_url in result['queues']:
            queue_name = queue_url.split('/')[-1]
            is_fifo = queue_name.endswith('.fifo')
            queues.append({
                'queue_url': queue_url,
                'queue_name': queue_name,
                'is_fifo': is_fifo,
            })
    
    context = {
        'connection_id': connection_id,
        'connection': connection,
        'queues': queues,
    }
    
    return render(request, 'explorer/playground.html', context)


@require_http_methods(["POST"])
def playground_send_message(request, connection_id):
    """AJAX endpoint to send a message to a queue."""
    connection = get_connection(request, connection_id)
    
    if not connection:
        return JsonResponse({'success': False, 'error': 'Connection not found'}, status=404)
    
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)
    
    queue_url = data.get('queue_url')
    message_body = data.get('message_body', '')
    delay_seconds = int(data.get('delay_seconds', 0))
    message_group_id = data.get('message_group_id')
    
    if not queue_url:
        return JsonResponse({'success': False, 'error': 'Queue URL is required'}, status=400)
    
    if not message_body:
        return JsonResponse({'success': False, 'error': 'Message body is required'}, status=400)
    
    service = create_sqs_service(connection)
    result = service.send_message(
        queue_url=queue_url,
        message_body=message_body,
        delay_seconds=delay_seconds,
        message_group_id=message_group_id
    )
    
    return JsonResponse(result)


@require_http_methods(["POST"])
def playground_bulk_send(request, connection_id):
    """AJAX endpoint to send multiple sample messages to a queue."""
    connection = get_connection(request, connection_id)
    
    if not connection:
        return JsonResponse({'success': False, 'error': 'Connection not found'}, status=404)
    
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)
    
    queue_url = data.get('queue_url')
    count = int(data.get('count', 100))
    message_template = data.get('message_template')  # Optional
    
    if not queue_url:
        return JsonResponse({'success': False, 'error': 'Queue URL is required'}, status=400)
    
    if count < 1 or count > 10000:
        return JsonResponse({'success': False, 'error': 'Count must be between 1 and 10000'}, status=400)
    
    service = create_sqs_service(connection)
    result = service.send_messages_bulk(
        queue_url=queue_url,
        count=count,
        message_template=message_template
    )
    
    return JsonResponse(result)


@require_http_methods(["POST"])
def playground_poll_messages(request, connection_id):
    """AJAX endpoint to poll messages from a queue."""
    connection = get_connection(request, connection_id)
    
    if not connection:
        return JsonResponse({'success': False, 'error': 'Connection not found'}, status=404)
    
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)
    
    queue_url = data.get('queue_url')
    max_messages = min(max(1, int(data.get('max_messages', 10))), 10)
    delete_after_receive = data.get('delete_after_receive', False)
    
    if not queue_url:
        return JsonResponse({'success': False, 'error': 'Queue URL is required'}, status=400)
    
    service = create_sqs_service(connection)
    result = service.peek_messages(queue_url, max_messages=max_messages)
    
    # Delete messages if requested
    if delete_after_receive and result['success']:
        for msg in result.get('messages', []):
            receipt_handle = msg.get('receipt_handle')
            if receipt_handle:
                service.delete_message(queue_url, receipt_handle)
    
    return JsonResponse(result)


@require_http_methods(["POST"])
def create_queue_view(request, connection_id):
    """AJAX endpoint to create a new queue."""
    connection = get_connection(request, connection_id)
    
    if not connection:
        return JsonResponse({'success': False, 'error': 'Connection not found'}, status=404)
    
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)
    
    queue_name = data.get('queue_name', '').strip()
    is_fifo = data.get('is_fifo', False)
    visibility_timeout = int(data.get('visibility_timeout', 30))
    message_retention = int(data.get('message_retention', 345600))
    delay_seconds = int(data.get('delay_seconds', 0))
    
    if not queue_name:
        return JsonResponse({'success': False, 'error': 'Queue name is required'}, status=400)
    
    service = create_sqs_service(connection)
    result = service.create_queue(
        queue_name=queue_name,
        is_fifo=is_fifo,
        visibility_timeout=visibility_timeout,
        message_retention=message_retention,
        delay_seconds=delay_seconds
    )
    
    return JsonResponse(result)


@require_http_methods(["POST"])
def delete_queue_view(request, connection_id):
    """AJAX endpoint to delete a queue."""
    connection = get_connection(request, connection_id)
    
    if not connection:
        return JsonResponse({'success': False, 'error': 'Connection not found'}, status=404)
    
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'error': 'Invalid JSON'}, status=400)
    
    queue_url = data.get('queue_url', '').strip()
    
    if not queue_url:
        return JsonResponse({'success': False, 'error': 'Queue URL is required'}, status=400)
    
    service = create_sqs_service(connection)
    result = service.delete_queue(queue_url)
    
    return JsonResponse(result)


def get_aws_regions():
    """Get list of AWS regions for SQS."""
    return [
        ('us-east-1', 'US East (N. Virginia)'),
        ('us-east-2', 'US East (Ohio)'),
        ('us-west-1', 'US West (N. California)'),
        ('us-west-2', 'US West (Oregon)'),
        ('af-south-1', 'Africa (Cape Town)'),
        ('ap-east-1', 'Asia Pacific (Hong Kong)'),
        ('ap-south-1', 'Asia Pacific (Mumbai)'),
        ('ap-south-2', 'Asia Pacific (Hyderabad)'),
        ('ap-southeast-1', 'Asia Pacific (Singapore)'),
        ('ap-southeast-2', 'Asia Pacific (Sydney)'),
        ('ap-southeast-3', 'Asia Pacific (Jakarta)'),
        ('ap-northeast-1', 'Asia Pacific (Tokyo)'),
        ('ap-northeast-2', 'Asia Pacific (Seoul)'),
        ('ap-northeast-3', 'Asia Pacific (Osaka)'),
        ('ca-central-1', 'Canada (Central)'),
        ('eu-central-1', 'Europe (Frankfurt)'),
        ('eu-central-2', 'Europe (Zurich)'),
        ('eu-west-1', 'Europe (Ireland)'),
        ('eu-west-2', 'Europe (London)'),
        ('eu-west-3', 'Europe (Paris)'),
        ('eu-south-1', 'Europe (Milan)'),
        ('eu-south-2', 'Europe (Spain)'),
        ('eu-north-1', 'Europe (Stockholm)'),
        ('me-south-1', 'Middle East (Bahrain)'),
        ('me-central-1', 'Middle East (UAE)'),
        ('sa-east-1', 'South America (São Paulo)'),
    ]
