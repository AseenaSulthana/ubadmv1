import mysql.connector
from mysql.connector import Error
import datetime
import bcrypt
import logging
import json
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import random
import string
import numpy as np
import trimesh

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Database configuration
DB_CONFIG = {
    'port': 3306,
    'host': '127.0.0.1',  # Changed from 'localhost' to '127.0.0.1'
    'database': 'unbound3d',
    'user': 'root',
    'password': 'cookie'
}

# Email configuration
EMAIL_CONFIG = {
    'smtp_server': 'smtp.zoho.in',
    'smtp_port': 587,
    'email': 'support@unbound3d.com',
    'password': 'p8RWzm0DFFvm'
}

# Material and color config for backend validation and API
MATERIAL_CONFIG = {
    'FDM': {
        'PLA': ['Black', 'White', 'Yellow', 'Red', 'Blue', 'Grey'],
        'ABS': ['Black', 'White', 'Yellow', 'Red', 'Blue', 'Grey'],
        'PETG': ['Black', 'White', 'Yellow', 'Red', 'Blue', 'Grey'],
        'TPU': ['Black', 'White', 'Yellow', 'Red', 'Blue', 'Grey'],
        'ASA': ['Black', 'White', 'Yellow', 'Red', 'Blue', 'Grey'],
        'PA-CF': ['Black'],
        'PETG-CF': ['Black'],
    },
    'SLA': {
        'ABS': ['Grey', 'Transparent'],
        'Nylon': ['Grey', 'Transparent']
    },
    'SLS': {
        'Nylon': ['Grey'],
        'Nylon CF': ['Grey']
    }
}

# Allowed file extensions for uploads
ALLOWED_EXTENSIONS = {'stl', 'stp', 'step', 'obj', '3ds', 'ply', 'gcode'}

def allowed_file(filename):
    """Check if file extension is allowed."""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def get_file_dimensions(filepath, file_extension):
    """Extract dimensions and volume from supported file types."""
    try:
        if file_extension == 'stl':
            from stl import mesh
            model = mesh.Mesh.from_file(filepath)
            all_points = model.vectors.reshape(-1, 3)
            min_coords = np.min(all_points, axis=0)
            max_coords = np.max(all_points, axis=0)
            size = max_coords - min_coords
            volume = model.get_mass_properties()[0] if hasattr(model, 'get_mass_properties') else 0.0
            return ({
                'x': round(float(size[0]), 2),
                'y': round(float(size[1]), 2),
                'z': round(float(size[2]), 2)
            }, float(volume))
        elif file_extension in ['obj', 'ply', '3ds', 'step', 'stp']:
            mesh_obj = trimesh.load(filepath, force='mesh')
            if mesh_obj.is_empty:
                raise ValueError('Mesh is empty')
            bounds = mesh_obj.bounds
            size = bounds[1] - bounds[0]
            if isinstance(mesh_obj, trimesh.Trimesh) and hasattr(mesh_obj, 'volume'):
                volume = mesh_obj.volume
            else:
                volume = 0.0
            return ({
                'x': round(float(size[0]), 2),
                'y': round(float(size[1]), 2),
                'z': round(float(size[2]), 2)
            }, float(volume))
        elif file_extension == 'gcode':
            # GCODE: No geometry, so return 0s
            return ({'x': 0.0, 'y': 0.0, 'z': 0.0}, 0.0)
        else:
            logger.error(f"Unsupported file extension for dimension extraction: {file_extension}")
            return ({'x': 0.0, 'y': 0.0, 'z': 0.0}, 0.0)
    except Exception as e:
        logger.error(f"Error reading {file_extension} file: {e}")
        return ({'x': 0.0, 'y': 0.0, 'z': 0.0}, 0.0)

def get_db_connection():
    """Establish simple database connection with retry mechanism."""
    max_retries = 3
    retry_count = 0
    
    while retry_count < max_retries:
        try:
            # Use simple connection without pooling to avoid pool exhaustion
            connection = mysql.connector.connect(
                **DB_CONFIG,
                autocommit=True,
                connection_timeout=30,  # Increased timeout
                use_pure=True,  # Use pure Python implementation
                charset='utf8mb4',
                collation='utf8mb4_unicode_ci',
                # Basic SQL mode
                sql_mode='STRICT_TRANS_TABLES,NO_ZERO_DATE,NO_ZERO_IN_DATE,ERROR_FOR_DIVISION_BY_ZERO',
            )
            
            if connection.is_connected():
                logger.info("Database connection established successfully")
                return connection
            else:
                logger.error("Database connection failed - not connected")
                return None
                
        except mysql.connector.Error as e:
            logger.error(f"MySQL Error connecting to database (attempt {retry_count + 1}): {e}")
            retry_count += 1
            if retry_count < max_retries:
                import time
                time.sleep(2)  # Increased wait time
                continue
            return None
        except Exception as e:
            logger.error(f"Unexpected error connecting to database (attempt {retry_count + 1}): {e}")
            retry_count += 1
            if retry_count < max_retries:
                import time
                time.sleep(2)  # Increased wait time
                continue
            return None
    
    return None

def close_db_connection(connection):
    """Safely close database connection."""
    if connection:
        try:
            if connection.is_connected():
                connection.close()
                logger.debug("Database connection closed successfully")
        except Exception as e:
            logger.error(f"Error closing database connection: {e}")

def generate_custom_id(counter_type, year, user_id=None):
    """Generate custom ID using id_counters table."""
    connection = get_db_connection()
    if not connection:
        logger.error("Database connection failed")
        raise Exception("Database connection failed")
    cursor = connection.cursor()
    try:
        effective_user_id = 'GLOBAL' if counter_type == 'client' else user_id
        if counter_type != 'client':
            cursor.execute('SELECT user_id FROM users WHERE user_id = %s', (user_id,))
            if not cursor.fetchone():
                logger.error(f"User ID {user_id} does not exist")
                raise ValueError(f"User ID {user_id} does not exist")
        cursor.execute('''
            SELECT counter FROM id_counters 
            WHERE counter_type = %s AND year = %s AND user_id = %s
            FOR UPDATE
        ''', (counter_type, year, effective_user_id))
        result = cursor.fetchone()
        logger.debug(f"Counter query result: {result}")
        if result:
            # Ensure result[0] is an integer or can be converted to int
            value = result[0]
            counter = 1
            if isinstance(value, int):
                counter = value + 1
            elif isinstance(value, str) and value.isdigit():
                counter = int(value) + 1
            elif isinstance(value, float):
                counter = int(value) + 1
            # else: leave counter as 1 for any other type (date, None, etc.)
            cursor.execute('''
                UPDATE id_counters 
                SET counter = %s 
                WHERE counter_type = %s AND year = %s AND user_id = %s
            ''', (counter, counter_type, year, effective_user_id))
        else:
            counter = 1
            cursor.execute('''
                INSERT INTO id_counters (counter_type, year, user_id, counter)
                VALUES (%s, %s, %s, %s)
            ''', (counter_type, year, effective_user_id, counter))
        connection.commit()
        logger.debug(f"Counter updated/inserted: {counter}")
        if counter_type == 'client':
            generated_id = f"UB{year}C{counter}"
        elif counter_type == 'project':
            generated_id = f"{user_id}P{counter}"
        elif counter_type == 'quote':
            generated_id = f"{user_id}Q{counter}"
        elif counter_type == 'order':
            generated_id = f"{user_id}OR{counter}"
        elif counter_type == 'file':
            generated_id = f"{user_id}F{counter}"
        else:
            raise ValueError("Invalid counter type")
        logger.info(f"Generated ID: {generated_id}")
        return generated_id
    except Exception as e:
        connection.rollback()
        logger.error(f"Error in generate_custom_id: {e}")
        raise
    finally:
        cursor.close()
        connection.close()

def create_tables():
    """Create necessary database tables."""
    connection = get_db_connection()
    if connection:
        cursor = connection.cursor()
        try:
            # Users table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS users (
                    user_id VARCHAR(20) PRIMARY KEY,
                    name VARCHAR(255) NOT NULL,
                    designation VARCHAR(255),
                    company VARCHAR(100),
                    location VARCHAR(255),
                    purpose ENUM('personal', 'industry') NOT NULL,
                    mobile VARCHAR(20),
                    email VARCHAR(255) NOT NULL,
                    password VARCHAR(255) NOT NULL,
                    is_verified BOOLEAN DEFAULT FALSE,
                    ub_coins INT DEFAULT 5,  -- UB Coins, default 5 for all users
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    UNIQUE INDEX idx_email (email),
                    INDEX idx_purpose (purpose)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')
            # Insert dummy GLOBAL user
            cursor.execute('''
                INSERT IGNORE INTO users (user_id, name, email, password, purpose, is_verified)
                VALUES ('GLOBAL', 'Global Counter', 'global@unbound3d.com', %s, 'industry', TRUE)
            ''', (bcrypt.hashpw('dummy_password'.encode('utf-8'), bcrypt.gensalt()).decode('utf-8'),))

            # Admin table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS admins (
                    admin_id INT AUTO_INCREMENT PRIMARY KEY,
                    admin_type ENUM('superadmin', 'techadmin', 'support') NOT NULL UNIQUE,
                    name VARCHAR(255) NOT NULL,
                    designation VARCHAR(255) NOT NULL,
                    location VARCHAR(255) NOT NULL,
                    mobile VARCHAR(20) NOT NULL,
                    email VARCHAR(255) NOT NULL UNIQUE,
                    password VARCHAR(255) NOT NULL,
                    is_verified BOOLEAN DEFAULT FALSE,
                    is_active BOOLEAN DEFAULT TRUE,
                    last_login TIMESTAMP NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    INDEX idx_email (email),
                    INDEX idx_admin_type (admin_type)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Admin OTP codes table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS admin_otp_codes (
                    otp_id INT AUTO_INCREMENT PRIMARY KEY,
                    email VARCHAR(255) NOT NULL,
                    otp_code VARCHAR(6) NOT NULL,
                    expires_at TIMESTAMP NOT NULL,
                    is_used BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_email_otp (email, otp_code)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Admin login OTP codes table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS admin_login_otp_codes (
                    otp_id INT AUTO_INCREMENT PRIMARY KEY,
                    email VARCHAR(255) NOT NULL,
                    otp_code VARCHAR(6) NOT NULL,
                    expires_at TIMESTAMP NOT NULL,
                    is_used BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_email_otp (email, otp_code)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Admin sessions table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS admin_sessions (
                    session_id VARCHAR(255) PRIMARY KEY,
                    admin_id INT NOT NULL,
                    expires_at TIMESTAMP NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (admin_id) REFERENCES admins(admin_id) ON DELETE CASCADE,
                    INDEX idx_admin_id (admin_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # ID counters table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS id_counters (
                    counter_type ENUM('client', 'project', 'quote', 'order') NOT NULL,
                    year CHAR(4) NOT NULL,
                    user_id VARCHAR(20),
                    counter INT DEFAULT 0,
                    PRIMARY KEY (counter_type, year, user_id(20)),
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                    INDEX idx_user_id (user_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # OTP codes table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS otp_codes (
                    otp_id INT AUTO_INCREMENT PRIMARY KEY,
                    email VARCHAR(255) NOT NULL,
                    otp_code VARCHAR(6) NOT NULL,
                    expires_at TIMESTAMP NOT NULL,
                    is_used BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_email_otp (email, otp_code)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Projects table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS projects (
                    project_id VARCHAR(30) PRIMARY KEY,
                    user_id VARCHAR(20) NOT NULL,
                    project_name VARCHAR(255) NOT NULL,
                    file_count INT DEFAULT 0,
                    description TEXT,
                    purpose ENUM('functional', 'ideal') NOT NULL,
                    consultation BOOLEAN DEFAULT FALSE,
                    amount DECIMAL(10,2) DEFAULT 0.0,
                    status ENUM('uploaded','quoted','approved','printing','completed','delivered','paid') DEFAULT 'uploaded',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                    INDEX idx_user_id_status (user_id, status),
                    INDEX idx_project_name (project_name)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Project Files table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS project_files (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    file_id VARCHAR(30) NOT NULL,
                    project_id VARCHAR(30) NOT NULL,
                    filename VARCHAR(255) NOT NULL,
                    file_path VARCHAR(255) NOT NULL,
                    file_size INT NOT NULL,
                    file_type VARCHAR(10) NOT NULL,
                    is_configured BOOLEAN DEFAULT FALSE,
                    print_type VARCHAR(50),
                    material VARCHAR(50),
                    color VARCHAR(50),
                    infill_percentage INT DEFAULT 20,
                    scale FLOAT DEFAULT 1.0,
                    painting BOOLEAN DEFAULT FALSE,
                    electroplating BOOLEAN DEFAULT FALSE,
                    post_processing JSON,
                    dimensions JSON,
                    volume FLOAT DEFAULT 0.0,
                    quality VARCHAR(50) DEFAULT NULL,
                    file_description TEXT DEFAULT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE,
                    INDEX idx_project_id (project_id),
                    INDEX idx_file_id (file_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Quotes table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS quotes (
                    quote_id VARCHAR(30) PRIMARY KEY,
                    project_id VARCHAR(30) NOT NULL,
                    user_id VARCHAR(20) NOT NULL,
                    purpose ENUM('functional', 'ideal') NOT NULL,
                    no_of_files INT NOT NULL,
                    consultation BOOLEAN DEFAULT FALSE,
                    description TEXT,
                    total_price DECIMAL(10,2) NOT NULL,
                    breakdown JSON,
                    notes TEXT,
                    valid_until DATE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                    INDEX idx_user_id (user_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Orders table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS orders (
                    order_id VARCHAR(30) PRIMARY KEY,
                    project_id VARCHAR(30),
                    user_id VARCHAR(20) NOT NULL,
                    order_number VARCHAR(50) NOT NULL,
                    order_type ENUM('project', 'product') DEFAULT 'project',
                    total_amount DECIMAL(10,2) NOT NULL,
                    payment_status ENUM('pending', 'completed', 'failed') DEFAULT 'pending',
                    order_status ENUM('pending', 'approved', 'printing', 'completed', 'shipped', 'delivered') DEFAULT 'pending',
                    assigned_farm_id INT,
                    printer_id INT,
                    invoice_number VARCHAR(50),
                    shipping_address TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE SET NULL,
                    UNIQUE INDEX idx_order_number (order_number),
                    INDEX idx_user_id_status (user_id, order_status)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Products table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS products (
                    product_id INT AUTO_INCREMENT PRIMARY KEY,
                    name VARCHAR(255) NOT NULL,
                    category ENUM('printer', 'filament', 'accessory') NOT NULL,
                    description TEXT,
                    price INT NOT NULL,
                    stock_quantity INT DEFAULT 0,
                    specifications JSON,
                    images JSON,
                    is_active BOOLEAN DEFAULT TRUE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_category (category),
                    INDEX idx_name (name)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Cart table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS cart (
                    cart_id INT AUTO_INCREMENT PRIMARY KEY,
                    user_id VARCHAR(20) NOT NULL,
                    product_id INT NOT NULL,
                    quantity INT DEFAULT 1 CHECK (quantity > 0),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                    FOREIGN KEY (product_id) REFERENCES products(product_id) ON DELETE CASCADE,
                    INDEX idx_user_id (user_id),
                    UNIQUE INDEX idx_user_product (user_id, product_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Print farms table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS print_farms (
                    farm_id INT AUTO_INCREMENT PRIMARY KEY,
                    owner_id VARCHAR(20) NOT NULL,
                    farm_name VARCHAR(255) NOT NULL,
                    location VARCHAR(255) NOT NULL,
                    description TEXT,
                    is_active BOOLEAN DEFAULT TRUE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (owner_id) REFERENCES users(user_id) ON DELETE CASCADE,
                    INDEX idx_owner_id (owner_id),
                    INDEX idx_farm_name (farm_name)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Printers table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS printers (
                    printer_id INT AUTO_INCREMENT PRIMARY KEY,
                    farm_id INT NOT NULL,
                    printer_name VARCHAR(255) NOT NULL,
                    printer_model VARCHAR(255) NOT NULL,
                    print_technology ENUM('FDM', 'SLA', 'SLS') NOT NULL,
                    build_volume VARCHAR(100),
                    supported_materials JSON,
                    status ENUM('idle', 'printing', 'maintenance', 'offline') DEFAULT 'idle',
                    current_job_id INT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (farm_id) REFERENCES print_farms(farm_id) ON DELETE CASCADE,
                    INDEX idx_farm_id (farm_id),
                    INDEX idx_status (status)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Print jobs table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS print_jobs (
                    job_id INT AUTO_INCREMENT PRIMARY KEY,
                    order_id VARCHAR(30) NOT NULL,
                    printer_id INT NOT NULL,
                    job_status ENUM('queued', 'printing', 'paused', 'completed', 'failed') DEFAULT 'queued',
                    progress_percentage INT DEFAULT 0 CHECK (progress_percentage BETWEEN 0 AND 100),
                    current_layer INT DEFAULT 0,
                    total_layers INT DEFAULT 0,
                    estimated_time_remaining INT,
                    temperature_data JSON,
                    started_at TIMESTAMP NULL,
                    completed_at TIMESTAMP NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (order_id) REFERENCES orders(order_id) ON DELETE CASCADE,
                    FOREIGN KEY (printer_id) REFERENCES printers(printer_id) ON DELETE CASCADE,
                    INDEX idx_order_id (order_id),
                    INDEX idx_printer_id_status (printer_id, job_status)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Payments table for Razorpay
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS payments (
                    payment_id VARCHAR(50) PRIMARY KEY,
                    order_id VARCHAR(50) NOT NULL,
                    project_id VARCHAR(30) NOT NULL,
                    amount DECIMAL(10,2) NOT NULL,
                    status VARCHAR(20) NOT NULL,
                    razorpay_payment_id VARCHAR(50),
                    razorpay_order_id VARCHAR(50),
                    razorpay_signature VARCHAR(255),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE,
                    INDEX idx_project_id (project_id),
                    INDEX idx_order_id (order_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Contact messages table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS contact_messages (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    first_name VARCHAR(100) NOT NULL,
                    last_name VARCHAR(100) NOT NULL,
                    email VARCHAR(255) NOT NULL,
                    contact_number VARCHAR(30),
                    message TEXT NOT NULL,
                    status ENUM('new', 'in_progress', 'resolved', 'closed') DEFAULT 'new',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_email (email),
                    INDEX idx_status (status)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            # Contact message replies table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS contact_message_replies (
                    reply_id INT AUTO_INCREMENT PRIMARY KEY,
                    message_id INT NOT NULL,
                    admin_id INT NOT NULL,
                    reply_text TEXT NOT NULL,
                    is_internal BOOLEAN DEFAULT FALSE COMMENT 'TRUE for internal notes, FALSE for customer replies',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    FOREIGN KEY (message_id) REFERENCES contact_messages(id) ON DELETE CASCADE,
                    FOREIGN KEY (admin_id) REFERENCES admins(admin_id) ON DELETE CASCADE,
                    INDEX idx_message_id (message_id),
                    INDEX idx_admin_id (admin_id),
                    INDEX idx_created_at (created_at)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            ''')

            connection.commit()
        except Exception as e:
            connection.rollback()
            logger.error(f"Error creating tables: {e}")
        finally:
            cursor.close()
            connection.close()

def add_file_count_column():
    """Add file_count column to projects table if it does not exist."""
    connection = get_db_connection()
    if not connection:
        logger.error("Database connection failed for schema update.")
        return
    cursor = connection.cursor()
    try:
        cursor.execute("SHOW COLUMNS FROM projects LIKE 'file_count'")
        result = cursor.fetchone()
        if not result:
            cursor.execute("ALTER TABLE projects ADD COLUMN file_count INT DEFAULT 0")
            connection.commit()
            logger.info("Added 'file_count' column to 'projects' table.")
        else:
            logger.info("'file_count' column already exists in 'projects' table.")
    except Exception as e:
        logger.error(f"Error adding 'file_count' column: {e}")
    finally:
        cursor.close()
        connection.close()

# One-time schema fix (safe to leave, will do nothing if already fixed)
add_file_count_column()

# Add columns if not present (for migration)
def add_project_files_columns():
    connection = get_db_connection()
    if not connection:
        logger.error("Database connection failed for schema update.")
        return
    cursor = connection.cursor()
    try:
        cursor.execute("SHOW COLUMNS FROM project_files LIKE 'quality'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE project_files ADD COLUMN quality VARCHAR(50) DEFAULT NULL")
            logger.info("Added 'quality' column to 'project_files' table.")
        cursor.execute("SHOW COLUMNS FROM project_files LIKE 'file_description'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE project_files ADD COLUMN file_description TEXT DEFAULT NULL")
            logger.info("Added 'file_description' column to 'project_files' table.")
        connection.commit()
    except Exception as e:
        logger.error(f"Error adding columns to project_files: {e}")
    finally:
        cursor.close()
        connection.close()

def update_admin_type_enum():
    """Update admin_type ENUM to include 'support'"""
    connection = get_db_connection()
    if not connection:
        logger.error("Database connection failed for admin_type enum update.")
        return
    cursor = connection.cursor()
    try:
        # Check if 'support' is already in the ENUM
        cursor.execute("""
            SELECT COLUMN_TYPE 
            FROM INFORMATION_SCHEMA.COLUMNS 
            WHERE TABLE_SCHEMA = DATABASE() 
            AND TABLE_NAME = 'admins' 
            AND COLUMN_NAME = 'admin_type'
        """)
        result = cursor.fetchone()
        if result and 'support' not in result[0]:
            # Update the ENUM to include 'support'
            cursor.execute("""
                ALTER TABLE admins 
                MODIFY COLUMN admin_type ENUM('superadmin', 'techadmin', 'support') NOT NULL
            """)
            connection.commit()
            logger.info("Updated admin_type ENUM to include 'support'")
        else:
            logger.info("admin_type ENUM already includes 'support' or table doesn't exist")
    except Exception as e:
        logger.error(f"Error updating admin_type ENUM: {e}")
    finally:
        cursor.close()
        connection.close()

def update_contact_messages_table():
    """Update contact_messages table to include status column with new values"""
    connection = get_db_connection()
    if not connection:
        logger.error("Database connection failed for contact_messages update.")
        return
    cursor = connection.cursor()
    try:
        # Check if status column exists
        cursor.execute("SHOW COLUMNS FROM contact_messages LIKE 'status'")
        result = cursor.fetchone()
        if not result:
            cursor.execute("ALTER TABLE contact_messages ADD COLUMN status ENUM('new', 'in_progress', 'resolved', 'closed') DEFAULT 'new'")
            cursor.execute("ALTER TABLE contact_messages ADD INDEX idx_status (status)")
            connection.commit()
            logger.info("Added status column to contact_messages table")
        else:
            # Check if we need to update the ENUM values
            cursor.execute("SHOW COLUMNS FROM contact_messages WHERE Field = 'status'")
            column_info = cursor.fetchone()
            if column_info and 'in_progress' not in str(column_info):
                try:
                    cursor.execute("ALTER TABLE contact_messages MODIFY COLUMN status ENUM('new', 'in_progress', 'resolved', 'closed') DEFAULT 'new'")
                    connection.commit()
                    logger.info("Updated status column ENUM values in contact_messages table")
                except Exception as e:
                    logger.info("Status column ENUM already updated or update not needed")
            else:
                logger.info("Status column already exists with correct values in contact_messages table")
    except Exception as e:
        logger.error(f"Error updating contact_messages table: {e}")
    finally:
        cursor.close()
        connection.close()

add_project_files_columns()
update_admin_type_enum()
update_contact_messages_table()

def generate_otp():
    """Generate a 6-digit OTP."""
    return ''.join(random.choices(string.digits, k=6))

def send_otp_email(email, otp, is_admin=False, is_login=False):
    """Send OTP email for verification."""
    try:
        msg = MIMEMultipart()
        msg['From'] = EMAIL_CONFIG['email']
        msg['To'] = email
        
        if is_admin:
            if is_login:
                msg['Subject'] = "Unbound3D Admin - Login Verification OTP"
                body = f"""
                Security Alert: Admin Login Attempt
                
                Your admin login verification OTP is: {otp}
                
                This OTP will expire in 10 minutes.
                
                If you didn't attempt to login, please contact the system administrator immediately and change your password.
                
                Best regards,
                Unbound3D Security Team
                """
            else:
                msg['Subject'] = "Unbound3D Admin - Email Verification OTP"
                body = f"""
                Welcome to Unbound3D Admin Panel!
                
                Your admin verification OTP is: {otp}
                
                This OTP will expire in 10 minutes.
                
                If you didn't request this, please contact the system administrator immediately.
                
                Best regards,
                Unbound3D Admin Team
                """
        else:
            msg['Subject'] = "Unbound3D - Email Verification OTP"
            body = f"""
            Welcome to Unbound3D!
            
            Your email verification OTP is: {otp}
            
            This OTP will expire in 10 minutes.
            
            If you didn't request this, please ignore this email.
            
            Best regards,
            Unbound3D Team
            """
        
        msg.attach(MIMEText(body, 'plain'))
        
        server = smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['smtp_port'])
        server.starttls()
        server.login(EMAIL_CONFIG['email'], EMAIL_CONFIG['password'])
        server.sendmail(EMAIL_CONFIG['email'], email, msg.as_string())
        server.quit()
        
        logger.info(f"OTP email sent to {email}")
        return True
    except Exception as e:
        logger.error(f"Error sending email to {email}: {e}")
        return False

def send_email(email, subject, body, is_admin=False):
    """Send general email."""
    try:
        msg = MIMEMultipart()
        msg['From'] = EMAIL_CONFIG['email']
        msg['To'] = email
        msg['Subject'] = subject
        
        msg.attach(MIMEText(body, 'plain'))
        
        server = smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['smtp_port'])
        server.starttls()
        server.login(EMAIL_CONFIG['email'], EMAIL_CONFIG['password'])
        server.sendmail(EMAIL_CONFIG['email'], email, msg.as_string())
        server.quit()
        
        logger.info(f"Email sent to {email}")
        return True
    except Exception as e:
        logger.error(f"Error sending email to {email}: {e}")
        return False

def send_quote_email(email, name, project_name, quote_price):
    """Send quote email to user."""
    try:
        msg = MIMEMultipart()
        msg['From'] = EMAIL_CONFIG['email']
        msg['To'] = email
        msg['Subject'] = f"Quote Ready for {project_name} - Unbound3D"
        
        body = f"""
        Dear {name},
        
        Great news! Your quote for "{project_name}" is ready.
        
        Quote Amount: ₹{quote_price}
        Valid Until: {(datetime.date.today() + datetime.timedelta(days=30)).strftime('%B %d, %Y')}
        
        Please log in to your dashboard to review and accept the quote.
        
        Best regards,
        Unbound3D Team
        """
        
        msg.attach(MIMEText(body, 'plain'))
        
        server = smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['smtp_port'])
        server.starttls()
        server.login(EMAIL_CONFIG['email'], EMAIL_CONFIG['password'])
        server.sendmail(EMAIL_CONFIG['email'], email, msg.as_string())
        server.quit()
        
        logger.info(f"Quote email sent to {email}")
        return True
    except Exception as e:
        logger.error(f"Error sending quote email to {email}: {e}")
        return False

def insert_contact_message(first_name, last_name, email, contact_number, message):
    connection = get_db_connection()
    if not connection:
        return False
    cursor = connection.cursor()
    try:
        cursor.execute('''
            INSERT INTO contact_messages (first_name, last_name, email, contact_number, message)
            VALUES (%s, %s, %s, %s, %s)
        ''', (first_name, last_name, email, contact_number, message))
        connection.commit()
        return True
    except Exception as e:
        print('Error inserting contact message:', e)
        connection.rollback()
        return False
    finally:
        cursor.close()
        connection.close()

def insert_contact_message_reply(message_id, admin_id, reply_text, is_internal=False):
    """Insert a reply to a contact message"""
    connection = get_db_connection()
    if not connection:
        return False
    cursor = connection.cursor()
    try:
        cursor.execute('''
            INSERT INTO contact_message_replies (message_id, admin_id, reply_text, is_internal)
            VALUES (%s, %s, %s, %s)
        ''', (message_id, admin_id, reply_text, is_internal))
        connection.commit()
        logger.info(f"Contact message reply added by admin {admin_id}")
        return True
    except Exception as e:
        logger.error(f'Error inserting contact message reply: {e}')
        connection.rollback()
        return False
    finally:
        cursor.close()
        connection.close()

def get_contact_message_replies(message_id):
    """Get all replies for a specific contact message"""
    connection = get_db_connection()
    if not connection:
        return []
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute('''
            SELECT r.*, a.name as admin_name, a.admin_type
            FROM contact_message_replies r
            JOIN admins a ON r.admin_id = a.admin_id
            WHERE r.message_id = %s
            ORDER BY r.created_at ASC
        ''', (message_id,))
        replies = cursor.fetchall()
        return replies
    except Exception as e:
        logger.error(f'Error getting contact message replies: {e}')
        return []
    finally:
        cursor.close()
        connection.close()

def update_contact_message_status(message_id, status):
    """Update the status of a contact message"""
    connection = get_db_connection()
    if not connection:
        return False
    cursor = connection.cursor()
    try:
        cursor.execute('''
            UPDATE contact_messages 
            SET status = %s 
            WHERE id = %s
        ''', (status, message_id))
        connection.commit()
        logger.info(f"Contact message {message_id} status updated to {status}")
        return True
    except Exception as e:
        logger.error(f'Error updating contact message status: {e}')
        connection.rollback()
        return False
    finally:
        cursor.close()
        connection.close()

RAZORPAY_KEY_ID = 'rzp_live_SrimzLFuJGFzwZ'
RAZORPAY_KEY_SECRET = 'g1PBkCrLUfnGvzE4R2k8uHp6'

# Initialize tables on import
create_tables()
