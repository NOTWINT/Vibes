import psutil
from typing import Optional

def get_schema():
    return {
        "type": "function",
        "function": {
            "name": "system_stats_checker",
            "description": "Checks the current system statistics and performance metrics.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            },
            "examples": [
                {"input": {}, "output": "System stats and performance metrics retrieved successfully."}
            ]
        }
    }

def run(args, speak_func):
    try:
        # Get CPU usage
        cpu_usage = psutil.cpu_percent(interval=1)
        
        # Get memory usage
        memory_info = psutil.virtual_memory()
        total_memory = memory_info.total / (1024 ** 3)  # Convert bytes to GB
        used_memory = memory_info.used / (1024 ** 3)
        free_memory = memory_info.free / (1024 ** 3)
        
        # Get disk usage
        disk_usage = psutil.disk_usage('/')
        total_disk_space = disk_usage.total / (1024 ** 3)  # Convert bytes to GB
        used_disk_space = disk_usage.used / (1024 ** 3)
        free_disk_space = disk_usage.free / (1024 ** 3)
        
        # Get network usage
        net_io_counters = psutil.net_io_counters()
        total_bytes_sent = net_io_counters.bytes_sent / (1024 ** 2)  # Convert bytes to MB
        total_bytes_recv = net_io_counters.bytes_recv / (1024 ** 2)
        
        # Prepare the result message
        result_message = (
            f"CPU Usage: {cpu_usage}%\n"
            f"Memory Usage:\n"
            f"  Total: {total_memory:.2f} GB\n"
            f"  Used: {used_memory:.2f} GB\n"
            f"  Free: {free_memory:.2f} GB\n"
            f"Disk Usage:\n"
            f"  Total: {total_disk_space:.2f} GB\n"
            f"  Used: {used_disk_space:.2f} GB\n"
            f"  Free: {free_disk_space:.2f} GB\n"
            f"Network Usage:\n"
            f"  Bytes Sent: {total_bytes_sent:.2f} MB\n"
            f"  Bytes Received: {total_bytes_recv:.2f} MB"
        )
        
        speak_func(result_message)
    except Exception as e:
        speak_func(f"An error occurred while retrieving system stats: {str(e)}")

# Example usage
if __name__ == "__main__":
    run({}, lambda x: print(x))