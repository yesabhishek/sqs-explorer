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
