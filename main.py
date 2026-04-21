import os
import boto3
from dotenv import load_dotenv

load_dotenv()
bucket_name = os.getenv("S3_BUCKET_NAME")

s3 = boto3.client(
    "s3",
    aws_access_key_id = os.getenv("AWS_ACCESS_KEY_ID"),
    aws_secret_access_key = os.getenv("AWS_SECRET_ACCESS_KEY"),
    region_name = os.getenv("AWS_REGION")
)

folder_name = "metadata/"
# file_name = input("Enter name: ")
key = f"metadata/sellers.json"
l_path = f"chk.json"

resp = s3.list_objects_v2(Bucket = bucket_name, Prefix = folder_name)
files = [obj["Key"] for obj in resp.get("Contents",[]) if obj["Key"] != folder_name]

keys = [{"Key": obj["Key"]} for obj in resp.get("Contents",[])]

# if keys:
#     s3.delete_objects(Bucket = bucket_name, Delete = {"Objects": keys})

print((files))
#s3.download_file(bucket_name, key, l_path)
