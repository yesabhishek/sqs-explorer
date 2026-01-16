"""
AWS SQS Service Layer

This module provides functions to interact with AWS SQS queues.
All credentials are passed as parameters (stored in session).
"""

import boto3
from botocore.exceptions import ClientError, NoCredentialsError, EndpointConnectionError
from typing import Optional
import json


class SQSService:
    """Service class for AWS SQS operations."""
    
    def __init__(self, access_key: str, secret_key: str, region: str):
        """
        Initialize the SQS service with AWS credentials.
        
        Args:
            access_key: AWS Access Key ID
            secret_key: AWS Secret Access Key
            region: AWS Region (e.g., 'us-east-1')
        """
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region
        self._client = None
    
    @property
    def client(self):
        """Lazy initialization of boto3 SQS client."""
        if self._client is None:
            self._client = boto3.client(
                'sqs',
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key,
                region_name=self.region
            )
        return self._client
    
    def validate_credentials(self) -> dict:
        """
        Validate AWS credentials by attempting to list queues.
        
        Returns:
            dict with 'success' (bool) and 'message' (str) keys
        """
        try:
            self.client.list_queues(MaxResults=1)
            return {
                'success': True,
                'message': f'Successfully connected to AWS SQS in {self.region}'
            }
        except NoCredentialsError:
            return {
                'success': False,
                'message': 'Invalid AWS credentials provided'
            }
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            error_message = e.response.get('Error', {}).get('Message', str(e))
            return {
                'success': False,
                'message': f'AWS Error ({error_code}): {error_message}'
            }
        except EndpointConnectionError:
            return {
                'success': False,
                'message': f'Could not connect to AWS SQS endpoint in region {self.region}'
            }
        except Exception as e:
            return {
                'success': False,
                'message': f'Connection error: {str(e)}'
            }
    
    def list_queues(self, prefix: Optional[str] = None) -> dict:
        """
        List all SQS queues.
        
        Args:
            prefix: Optional prefix to filter queues
            
        Returns:
            dict with 'success', 'queues' (list of queue URLs), and 'message' keys
        """
        try:
            params = {}
            if prefix:
                params['QueueNamePrefix'] = prefix
            
            queues = []
            next_token = None
            
            while True:
                if next_token:
                    params['NextToken'] = next_token
                
                response = self.client.list_queues(**params)
                queues.extend(response.get('QueueUrls', []))
                
                next_token = response.get('NextToken')
                if not next_token:
                    break
            
            return {
                'success': True,
                'queues': queues,
                'message': f'Found {len(queues)} queues'
            }
        except ClientError as e:
            return {
                'success': False,
                'queues': [],
                'message': f'Error listing queues: {str(e)}'
            }
        except Exception as e:
            return {
                'success': False,
                'queues': [],
                'message': f'Error: {str(e)}'
            }
    
    def get_queue_attributes(self, queue_url: str) -> dict:
        """
        Get all attributes of a queue.
        
        Args:
            queue_url: The URL of the SQS queue
            
        Returns:
            dict with 'success', 'attributes', and 'message' keys
        """
        try:
            response = self.client.get_queue_attributes(
                QueueUrl=queue_url,
                AttributeNames=['All']
            )
            
            attributes = response.get('Attributes', {})
            
            # Parse the redrive policy if it exists
            redrive_policy = attributes.get('RedrivePolicy')
            if redrive_policy:
                try:
                    attributes['RedrivePolicyParsed'] = json.loads(redrive_policy)
                except json.JSONDecodeError:
                    attributes['RedrivePolicyParsed'] = None
            
            return {
                'success': True,
                'attributes': attributes,
                'message': 'Queue attributes retrieved successfully'
            }
        except ClientError as e:
            return {
                'success': False,
                'attributes': {},
                'message': f'Error getting queue attributes: {str(e)}'
            }
        except Exception as e:
            return {
                'success': False,
                'attributes': {},
                'message': f'Error: {str(e)}'
            }
    
    def get_queue_details(self, queue_url: str) -> dict:
        """
        Get comprehensive queue details including name, attributes, and stats.
        
        Args:
            queue_url: The URL of the SQS queue
            
        Returns:
            dict with queue details
        """
        attr_result = self.get_queue_attributes(queue_url)
        
        if not attr_result['success']:
            return attr_result
        
        attributes = attr_result['attributes']
        
        # Extract queue name from URL
        queue_name = queue_url.split('/')[-1]
        
        # Determine if this is a DLQ or has a DLQ
        is_dlq = '-dlq' in queue_name.lower() or '_dlq' in queue_name.lower() or queue_name.lower().endswith('dlq')
        
        # Get DLQ info from redrive policy
        dlq_arn = None
        max_receive_count = None
        redrive_policy = attributes.get('RedrivePolicyParsed')
        if redrive_policy:
            dlq_arn = redrive_policy.get('deadLetterTargetArn')
            max_receive_count = redrive_policy.get('maxReceiveCount')
        
        return {
            'success': True,
            'queue_url': queue_url,
            'queue_name': queue_name,
            'queue_arn': attributes.get('QueueArn', ''),
            'is_fifo': queue_name.endswith('.fifo'),
            'is_dlq': is_dlq,
            'created_timestamp': attributes.get('CreatedTimestamp'),
            'last_modified_timestamp': attributes.get('LastModifiedTimestamp'),
            'visibility_timeout': int(attributes.get('VisibilityTimeoutSeconds', 30)),
            'message_retention_period': int(attributes.get('MessageRetentionPeriod', 345600)),
            'max_message_size': int(attributes.get('MaximumMessageSize', 262144)),
            'delay_seconds': int(attributes.get('DelaySeconds', 0)),
            'receive_message_wait_time': int(attributes.get('ReceiveMessageWaitTimeSeconds', 0)),
            # Message counts
            'messages_available': int(attributes.get('ApproximateNumberOfMessages', 0)),
            'messages_in_flight': int(attributes.get('ApproximateNumberOfMessagesNotVisible', 0)),
            'messages_delayed': int(attributes.get('ApproximateNumberOfMessagesDelayed', 0)),
            # DLQ configuration
            'dlq_arn': dlq_arn,
            'max_receive_count': max_receive_count,
            # Raw attributes for reference
            'raw_attributes': attributes,
            'message': 'Queue details retrieved successfully'
        }
    
    def peek_messages(self, queue_url: str, max_messages: int = 10) -> dict:
        """
        Peek at messages in the queue without consuming them.
        Uses short visibility timeout to quickly return messages.
        
        Args:
            queue_url: The URL of the SQS queue
            max_messages: Maximum number of messages to retrieve (1-10)
            
        Returns:
            dict with 'success', 'messages', and 'message' keys
        """
        try:
            max_messages = min(max(1, max_messages), 10)  # Clamp to 1-10
            
            response = self.client.receive_message(
                QueueUrl=queue_url,
                MaxNumberOfMessages=max_messages,
                VisibilityTimeout=1,  # Very short timeout so messages become visible again quickly
                WaitTimeSeconds=1,
                AttributeNames=['All'],
                MessageAttributeNames=['All']
            )
            
            messages = []
            for msg in response.get('Messages', []):
                messages.append({
                    'message_id': msg.get('MessageId'),
                    'receipt_handle': msg.get('ReceiptHandle'),
                    'body': msg.get('Body'),
                    'body_preview': msg.get('Body', '')[:200] + ('...' if len(msg.get('Body', '')) > 200 else ''),
                    'md5_of_body': msg.get('MD5OfBody'),
                    'attributes': msg.get('Attributes', {}),
                    'message_attributes': msg.get('MessageAttributes', {}),
                    'sent_timestamp': msg.get('Attributes', {}).get('SentTimestamp'),
                    'approximate_receive_count': msg.get('Attributes', {}).get('ApproximateReceiveCount'),
                    'sender_id': msg.get('Attributes', {}).get('SenderId'),
                })
            
            return {
                'success': True,
                'messages': messages,
                'count': len(messages),
                'message': f'Retrieved {len(messages)} messages'
            }
        except ClientError as e:
            return {
                'success': False,
                'messages': [],
                'count': 0,
                'message': f'Error receiving messages: {str(e)}'
            }
        except Exception as e:
            return {
                'success': False,
                'messages': [],
                'count': 0,
                'message': f'Error: {str(e)}'
            }
    
    def get_dlq_for_queue(self, queue_url: str) -> dict:
        """
        Get the Dead Letter Queue associated with a queue.
        
        Args:
            queue_url: The URL of the SQS queue
            
        Returns:
            dict with DLQ details or None if no DLQ configured
        """
        details = self.get_queue_details(queue_url)
        
        if not details['success']:
            return details
        
        dlq_arn = details.get('dlq_arn')
        if not dlq_arn:
            return {
                'success': True,
                'has_dlq': False,
                'dlq': None,
                'message': 'No Dead Letter Queue configured'
            }
        
        # Try to get the DLQ URL from the ARN
        try:
            response = self.client.get_queue_url(
                QueueName=dlq_arn.split(':')[-1]
            )
            dlq_url = response.get('QueueUrl')
            
            # Get DLQ details
            dlq_details = self.get_queue_details(dlq_url)
            
            return {
                'success': True,
                'has_dlq': True,
                'dlq': dlq_details,
                'dlq_url': dlq_url,
                'max_receive_count': details.get('max_receive_count'),
                'message': 'Dead Letter Queue found'
            }
        except ClientError:
            return {
                'success': True,
                'has_dlq': True,
                'dlq': None,
                'dlq_arn': dlq_arn,
                'message': f'DLQ configured but could not retrieve details (ARN: {dlq_arn})'
            }
    
    def send_message(self, queue_url: str, message_body: str, delay_seconds: int = 0,
                     message_group_id: Optional[str] = None, 
                     message_deduplication_id: Optional[str] = None,
                     message_attributes: Optional[dict] = None) -> dict:
        """
        Send a message to an SQS queue.
        
        Args:
            queue_url: The URL of the SQS queue
            message_body: The message content
            delay_seconds: Delay before message becomes visible (0-900 seconds)
            message_group_id: Required for FIFO queues
            message_deduplication_id: Optional for FIFO queues (uses content-based dedup if not provided)
            message_attributes: Optional message attributes
            
        Returns:
            dict with 'success', 'message_id', and 'message' keys
        """
        try:
            delay_seconds = min(max(0, delay_seconds), 900)  # Clamp to 0-900
            
            params = {
                'QueueUrl': queue_url,
                'MessageBody': message_body,
                'DelaySeconds': delay_seconds,
            }
            
            # Check if FIFO queue
            is_fifo = queue_url.endswith('.fifo')
            if is_fifo:
                if not message_group_id:
                    message_group_id = 'default'
                params['MessageGroupId'] = message_group_id
                if message_deduplication_id:
                    params['MessageDeduplicationId'] = message_deduplication_id
            
            if message_attributes:
                params['MessageAttributes'] = message_attributes
            
            response = self.client.send_message(**params)
            
            return {
                'success': True,
                'message_id': response.get('MessageId'),
                'md5_of_body': response.get('MD5OfMessageBody'),
                'message': 'Message sent successfully'
            }
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            error_message = e.response.get('Error', {}).get('Message', str(e))
            return {
                'success': False,
                'message_id': None,
                'message': f'Failed to send message ({error_code}): {error_message}'
            }
        except Exception as e:
            return {
                'success': False,
                'message_id': None,
                'message': f'Error: {str(e)}'
            }
    
    def send_messages_bulk(self, queue_url: str, count: int = 100, 
                           message_template: Optional[str] = None) -> dict:
        """
        Send multiple sample messages to an SQS queue for testing.
        Uses batch sending for efficiency (10 messages per API call).
        
        Args:
            queue_url: The URL of the SQS queue
            count: Number of messages to send (1-10000)
            message_template: Optional template for message body. 
                             Use {index} for message number, {timestamp} for current time.
                             Defaults to a sample JSON payload.
            
        Returns:
            dict with 'success', 'sent_count', 'failed_count', and 'message' keys
        """
        import time
        import uuid
        
        count = min(max(1, count), 10000)  # Clamp to 1-10000
        
        if not message_template:
            message_template = '{{"index": {index}, "timestamp": "{timestamp}", "sample_data": "Test message for SQS Explorer", "uuid": "{uuid}"}}'
        
        is_fifo = queue_url.endswith('.fifo')
        sent_count = 0
        failed_count = 0
        errors = []
        
        try:
            # Process in batches of 10 (SQS limit)
            for batch_start in range(0, count, 10):
                batch_end = min(batch_start + 10, count)
                entries = []
                
                for i in range(batch_start, batch_end):
                    msg_uuid = str(uuid.uuid4())
                    timestamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
                    
                    message_body = message_template.format(
                        index=i + 1,
                        timestamp=timestamp,
                        uuid=msg_uuid
                    )
                    
                    entry = {
                        'Id': str(i),
                        'MessageBody': message_body,
                    }
                    
                    if is_fifo:
                        entry['MessageGroupId'] = 'bulk-test'
                        entry['MessageDeduplicationId'] = msg_uuid
                    
                    entries.append(entry)
                
                # Send batch
                response = self.client.send_message_batch(
                    QueueUrl=queue_url,
                    Entries=entries
                )
                
                sent_count += len(response.get('Successful', []))
                failed_entries = response.get('Failed', [])
                failed_count += len(failed_entries)
                
                if failed_entries:
                    errors.extend([f.get('Message', 'Unknown error') for f in failed_entries[:3]])
            
            success = failed_count == 0
            
            return {
                'success': success,
                'sent_count': sent_count,
                'failed_count': failed_count,
                'total_requested': count,
                'message': f'Successfully sent {sent_count} of {count} messages' + 
                          (f' ({failed_count} failed)' if failed_count > 0 else '')
            }
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            error_message = e.response.get('Error', {}).get('Message', str(e))
            return {
                'success': False,
                'sent_count': sent_count,
                'failed_count': count - sent_count,
                'message': f'Bulk send failed ({error_code}): {error_message}'
            }
        except Exception as e:
            return {
                'success': False,
                'sent_count': sent_count,
                'failed_count': count - sent_count,
                'message': f'Error: {str(e)}'
            }
    
    def delete_message(self, queue_url: str, receipt_handle: str) -> dict:
        """
        Delete a message from an SQS queue.
        
        Args:
            queue_url: The URL of the SQS queue
            receipt_handle: The receipt handle of the message to delete
            
        Returns:
            dict with 'success' and 'message' keys
        """
        try:
            self.client.delete_message(
                QueueUrl=queue_url,
                ReceiptHandle=receipt_handle
            )
            return {
                'success': True,
                'message': 'Message deleted successfully'
            }
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            error_message = e.response.get('Error', {}).get('Message', str(e))
            return {
                'success': False,
                'message': f'Failed to delete message ({error_code}): {error_message}'
            }
        except Exception as e:
            return {
                'success': False,
                'message': f'Error: {str(e)}'
            }
    
    def create_queue(self, queue_name: str, is_fifo: bool = False,
                     visibility_timeout: int = 30, message_retention: int = 345600,
                     delay_seconds: int = 0) -> dict:
        """
        Create a new SQS queue.
        
        Args:
            queue_name: Name of the queue to create
            is_fifo: Whether to create a FIFO queue
            visibility_timeout: Default visibility timeout in seconds (0-43200)
            message_retention: Message retention period in seconds (60-1209600)
            delay_seconds: Default delay for messages (0-900)
            
        Returns:
            dict with 'success', 'queue_url', and 'message' keys
        """
        try:
            # Validate and clamp values
            visibility_timeout = min(max(0, visibility_timeout), 43200)
            message_retention = min(max(60, message_retention), 1209600)
            delay_seconds = min(max(0, delay_seconds), 900)
            
            # Handle FIFO queue naming
            if is_fifo and not queue_name.endswith('.fifo'):
                queue_name = f'{queue_name}.fifo'
            
            attributes = {
                'VisibilityTimeout': str(visibility_timeout),
                'MessageRetentionPeriod': str(message_retention),
                'DelaySeconds': str(delay_seconds),
            }
            
            if is_fifo:
                attributes['FifoQueue'] = 'true'
                attributes['ContentBasedDeduplication'] = 'true'
            
            response = self.client.create_queue(
                QueueName=queue_name,
                Attributes=attributes
            )
            
            return {
                'success': True,
                'queue_url': response.get('QueueUrl'),
                'queue_name': queue_name,
                'message': f'Queue "{queue_name}" created successfully'
            }
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            error_message = e.response.get('Error', {}).get('Message', str(e))
            return {
                'success': False,
                'queue_url': None,
                'message': f'Failed to create queue ({error_code}): {error_message}'
            }
        except Exception as e:
            return {
                'success': False,
                'queue_url': None,
                'message': f'Error: {str(e)}'
            }
    
    def delete_queue(self, queue_url: str) -> dict:
        """
        Delete an SQS queue.
        
        Args:
            queue_url: The URL of the SQS queue to delete
            
        Returns:
            dict with 'success' and 'message' keys
        """
        try:
            self.client.delete_queue(QueueUrl=queue_url)
            queue_name = queue_url.split('/')[-1]
            return {
                'success': True,
                'message': f'Queue "{queue_name}" deleted successfully'
            }
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            error_message = e.response.get('Error', {}).get('Message', str(e))
            return {
                'success': False,
                'message': f'Failed to delete queue ({error_code}): {error_message}'
            }
        except Exception as e:
            return {
                'success': False,
                'message': f'Error: {str(e)}'
            }
    
    def get_queues_summary(self) -> dict:
        """
        Get a summary of all queues with their message counts.
        
        Returns:
            dict with 'success', 'queues', 'summary', and 'message' keys
        """
        list_result = self.list_queues()
        
        if not list_result['success']:
            return list_result
        
        queues = []
        total_messages = 0
        total_in_flight = 0
        total_delayed = 0
        dlq_count = 0
        fifo_count = 0
        
        for queue_url in list_result['queues']:
            details = self.get_queue_details(queue_url)
            if details['success']:
                queues.append(details)
                total_messages += details.get('messages_available', 0)
                total_in_flight += details.get('messages_in_flight', 0)
                total_delayed += details.get('messages_delayed', 0)
                if details.get('is_dlq'):
                    dlq_count += 1
                if details.get('is_fifo'):
                    fifo_count += 1
        
        return {
            'success': True,
            'queues': queues,
            'summary': {
                'total_queues': len(queues),
                'total_messages': total_messages,
                'total_in_flight': total_in_flight,
                'total_delayed': total_delayed,
                'dlq_count': dlq_count,
                'fifo_count': fifo_count,
            },
            'message': f'Retrieved summary for {len(queues)} queues'
        }


def create_sqs_service(credentials: dict) -> SQSService:
    """
    Factory function to create an SQSService from a credentials dict.
    
    Args:
        credentials: dict with 'access_key', 'secret_key', and 'region' keys
        
    Returns:
        SQSService instance
    """
    return SQSService(
        access_key=credentials.get('access_key', ''),
        secret_key=credentials.get('secret_key', ''),
        region=credentials.get('region', 'us-east-1')
    )
