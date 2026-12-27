"""
R2 Storage Utility Module

This module provides utilities for uploading files to Cloudflare R2 storage
and generating signed URLs for secure file access.
"""

import boto3
import os
from botocore.exceptions import ClientError
import mimetypes
import logging

# Configure logging
logger = logging.getLogger(__name__)

class R2Storage:
    def __init__(self):
        """
        Initialize R2 storage client
        """
        self.access_key_id = os.getenv('R2_ACCESS_KEY_ID')
        self.secret_access_key = os.getenv('R2_SECRET_ACCESS_KEY')
        self.bucket_name = os.getenv('R2_BUCKET_NAME')
        self.account_id = os.getenv('R2_ACCOUNT_ID')
        self.region = os.getenv('R2_REGION', 'auto')
        
        # Construct the R2 endpoint URL
        self.endpoint_url = f"https://{self.account_id}.r2.cloudflarestorage.com"
        
        # Initialize the S3 client for R2
        self.s3_client = boto3.client(
            's3',
            endpoint_url=self.endpoint_url,
            aws_access_key_id=self.access_key_id,
            aws_secret_access_key=self.secret_access_key,
            region_name=self.region
        )
        
        # Validate configuration
        if not all([self.access_key_id, self.secret_access_key, self.bucket_name, self.account_id]):
            raise ValueError("R2 configuration is incomplete. Please set R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET_NAME, and R2_ACCOUNT_ID environment variables.")
    
    def upload_file(self, file_path, object_key, content_type=None):
        """
        Upload a file to R2 storage

        Args:
            file_path (str): Local path to the file to upload
            object_key (str): Key to store the file as in R2
            content_type (str, optional): Content type of the file. If not provided, it will be guessed.

        Returns:
            bool: True if upload was successful, False otherwise
        """
        print(f"DEBUG R2: Attempting to upload file from {file_path} to object key {object_key}")
        try:
            # Guess content type if not provided
            if not content_type:
                content_type, _ = mimetypes.guess_type(file_path)
                if not content_type:
                    content_type = 'application/octet-stream'

            print(f"DEBUG R2: Using content type {content_type}")

            # Upload file to R2
            with open(file_path, 'rb') as file_data:
                self.s3_client.upload_fileobj(
                    file_data,
                    self.bucket_name,
                    object_key,
                    ExtraArgs={'ContentType': content_type}
                )

            print(f"DEBUG R2: File uploaded successfully to R2: {object_key}")
            logger.info(f"File uploaded successfully to R2: {object_key}")
            return True

        except FileNotFoundError:
            print(f"DEBUG R2: File not found: {file_path}")
            logger.error(f"File not found: {file_path}")
            return False
        except ClientError as e:
            print(f"DEBUG R2: Error uploading file to R2: {str(e)}")
            logger.error(f"Error uploading file to R2: {str(e)}")
            return False
        except Exception as e:
            print(f"DEBUG R2: Unexpected error uploading file to R2: {str(e)}")
            logger.error(f"Unexpected error uploading file to R2: {str(e)}")
            return False
    
    def generate_signed_url(self, object_key, expiration_days=1):
        """
        Generate a signed URL for a file in R2 storage
        
        Args:
            object_key (str): Key of the file in R2
            expiration_days (int): Number of days until the URL expires (default: 1)
        
        Returns:
            str: Signed URL for the file, or None if an error occurred
        """
        try:
            # Calculate expiration time
            expiration_seconds = int(expiration_days * 24 * 60 * 60)
            
            # Generate presigned URL
            signed_url = self.s3_client.generate_presigned_url(
                'get_object',
                Params={'Bucket': self.bucket_name, 'Key': object_key},
                ExpiresIn=expiration_seconds
            )
            
            logger.info(f"Signed URL generated for: {object_key}")
            return signed_url
            
        except ClientError as e:
            logger.error(f"Error generating signed URL: {str(e)}")
            return None
        except Exception as e:
            logger.error(f"Unexpected error generating signed URL: {str(e)}")
            return None
    
    def generate_public_url(self, object_key):
        """
        Generate a public URL for a file in R2 storage
        
        Args:
            object_key (str): Key of the file in R2
        
        Returns:
            str: Public URL for the file
        """
        return f"https://{self.bucket_name}.{self.account_id}.r2.cloudflarestorage.com/{object_key}"
    
    def file_exists(self, object_key):
        """
        Check if a file exists in R2 storage
        
        Args:
            object_key (str): Key of the file in R2
        
        Returns:
            bool: True if file exists, False otherwise
        """
        try:
            self.s3_client.head_object(Bucket=self.bucket_name, Key=object_key)
            return True
        except ClientError as e:
            if e.response['Error']['Code'] == '404':
                return False
            else:
                logger.error(f"Error checking if file exists: {str(e)}")
                return False
    
    def delete_file(self, object_key):
        """
        Delete a file from R2 storage
        
        Args:
            object_key (str): Key of the file in R2
        
        Returns:
            bool: True if deletion was successful, False otherwise
        """
        try:
            self.s3_client.delete_object(Bucket=self.bucket_name, Key=object_key)
            logger.info(f"File deleted successfully from R2: {object_key}")
            return True
        except ClientError as e:
            logger.error(f"Error deleting file from R2: {str(e)}")
            return False
        except Exception as e:
            logger.error(f"Unexpected error deleting file from R2: {str(e)}")
            return False

# Global instance of R2Storage
r2_storage = None

def get_r2_storage():
    """
    Get the global R2Storage instance, creating it if it doesn't exist
    """
    global r2_storage
    if r2_storage is None:
        try:
            r2_storage = R2Storage()
        except ValueError as e:
            logger.error(f"Failed to initialize R2 storage: {str(e)}")
            raise
    return r2_storage

def upload_file_to_r2(file_path, object_key, content_type=None):
    """
    Upload a file to R2 storage
    
    Args:
        file_path (str): Local path to the file to upload
        object_key (str): Key to store the file as in R2
        content_type (str, optional): Content type of the file
    
    Returns:
        bool: True if upload was successful, False otherwise
    """
    r2 = get_r2_storage()
    return r2.upload_file(file_path, object_key, content_type)

def generate_signed_url(object_key, expiration_days=1):
    """
    Generate a signed URL for a file in R2 storage
    
    Args:
        object_key (str): Key of the file in R2
        expiration_days (int): Number of days until the URL expires (default: 1)
    
    Returns:
        str: Signed URL for the file, or None if an error occurred
    """
    r2 = get_r2_storage()
    return r2.generate_signed_url(object_key, expiration_days)

def generate_public_url(object_key):
    """
    Generate a public URL for a file in R2 storage
    
    Args:
        object_key (str): Key of the file in R2
    
    Returns:
        str: Public URL for the file
    """
    r2 = get_r2_storage()
    return r2.generate_public_url(object_key)

def get_file_url_by_id(file_id):
    """
    Generate a public URL for a file using its database ID
    
    Args:
        file_id (int): ID of the file in the database
    
    Returns:
        str: Public URL for the file, or None if not found
    """
    from hms.models import FileUpload
    
    try:
        from hms.services.qf_tenancy import tenant_get
        file_upload = tenant_get(FileUpload, file_id)
        if file_upload:
            # Construct object key from stored filename
            # Assuming the stored filename contains the full path info
            # Extract just the filename part for the object key
            import os
            object_key = os.path.basename(file_upload.stored_filename)
            return generate_public_url(object_key)
        return None
    except Exception as e:
        logger.error(f"Error getting file URL by ID: {str(e)}")
        return None