import streamlit as st
import pandas as pd
import re
import time
import sqlite3
import json
import random
from datetime import datetime, timedelta
import streamlit.components.v1 as components
from typing import List, Dict, Any, Optional
import os
import base64
from io import BytesIO
import hashlib


# --- 新增：时间格式化函数（解决第5个问题） ---
def format_time(total_seconds):
    """
    将秒数格式化为易读的时间字符串
    示例：
        65 -> "1分5秒"
        3665 -> "1小时1分5秒"
    """
    total_seconds = int(total_seconds)

    if total_seconds <= 0:
        return "0秒"

    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60

    parts = []
    if hours > 0:
        parts.append(f"{hours}小时")
    if minutes > 0:
        parts.append(f"{minutes}分")
    if seconds > 0 or not parts:  # 至少显示秒，即使为0
        parts.append(f"{seconds}秒")

    return "".join(parts)

# --- 数据库操作模块 (SQLite) ---
DB_FILE = 'quiz.db'


def init_db():
    """初始化数据库表 - 增强版，确保表结构完整"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    # 创建错题表 - 使用IF NOT EXISTS确保不会重复创建
    c.execute('''CREATE TABLE IF NOT EXISTS wrong_book
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  question TEXT,
                  question_type TEXT,
                  full_data TEXT,
                  file_name TEXT,
                  error_count INTEGER DEFAULT 1,
                  first_wrong_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  last_wrong_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  added_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')

    # 创建学习记录表
    c.execute('''CREATE TABLE IF NOT EXISTS study_stats
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  date DATE DEFAULT CURRENT_DATE,
                  total_questions INTEGER,
                  correct_answers INTEGER,
                  total_time INTEGER,
                  accuracy REAL)''')

    # 创建题库信息表
    c.execute('''CREATE TABLE IF NOT EXISTS question_banks
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  bank_name TEXT NOT NULL,
                  file_name TEXT,
                  file_hash TEXT UNIQUE,
                  total_questions INTEGER,
                  question_types TEXT,
                  import_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  last_used_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  is_active INTEGER DEFAULT 0)''')

    # 创建题库题目表
    c.execute('''CREATE TABLE IF NOT EXISTS bank_questions
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  bank_id INTEGER,
                  question_hash TEXT,
                  question_data TEXT,
                  FOREIGN KEY (bank_id) REFERENCES question_banks(id) ON DELETE CASCADE)''')

    # 创建学习进度表
    c.execute('''CREATE TABLE IF NOT EXISTS study_progress
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  bank_id INTEGER,
                  practice_mode TEXT,
                  current_index INTEGER DEFAULT 0,
                  question_results TEXT,
                  start_time TIMESTAMP,
                  last_update TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  is_completed INTEGER DEFAULT 0,
                  total_questions INTEGER,
                  FOREIGN KEY (bank_id) REFERENCES question_banks(id) ON DELETE CASCADE)''')

    # 更健壮的ALTER TABLE方法 - 检查列是否存在
    def add_column_if_not_exists(table_name, column_name, column_type):
        """检查并添加列（如果不存在）"""
        try:
            # 尝试查询该列
            c.execute(f"SELECT {column_name} FROM {table_name} LIMIT 1")
        except sqlite3.OperationalError:
            # 列不存在，添加它
            try:
                c.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")
                conn.commit()
                print(f"已添加列 {table_name}.{column_name}")
            except Exception as e:
                print(f"添加列 {column_name} 失败: {e}")

    # 确保wrong_book表有所有必需的列
    add_column_if_not_exists('wrong_book', 'file_name', 'TEXT')
    add_column_if_not_exists('wrong_book', 'error_count', 'INTEGER DEFAULT 1')
    add_column_if_not_exists('wrong_book', 'first_wrong_time', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP')
    add_column_if_not_exists('wrong_book', 'last_wrong_time', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP')

    # 创建索引提高查询性能
    c.execute("CREATE INDEX IF NOT EXISTS idx_question ON wrong_book(question)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_date ON study_stats(date)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_file_name ON wrong_book(file_name)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_bank_hash ON question_banks(file_hash)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_bank_active ON question_banks(is_active)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_question_bank ON bank_questions(bank_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_question_hash ON bank_questions(question_hash)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_progress_bank ON study_progress(bank_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_progress_completed ON study_progress(is_completed)")

    conn.commit()
    conn.close()

    # 强制重新检查数据库结构
    verify_db_structure()


def verify_db_structure():
    """验证数据库表结构完整性"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        # 检查wrong_book表结构
        c.execute("PRAGMA table_info(wrong_book)")
        columns = [col[1] for col in c.fetchall()]

        required_columns = ['id', 'question', 'question_type', 'full_data', 'file_name',
                            'error_count', 'first_wrong_time', 'last_wrong_time', 'added_time']

        missing_columns = [col for col in required_columns if col not in columns]

        if missing_columns:
            print(f"数据库表结构不完整，缺失列: {missing_columns}")
            # 尝试修复
            for col in missing_columns:
                if col == 'error_count':
                    c.execute("ALTER TABLE wrong_book ADD COLUMN error_count INTEGER DEFAULT 1")
                elif col in ['first_wrong_time', 'last_wrong_time', 'added_time']:
                    c.execute(f"ALTER TABLE wrong_book ADD COLUMN {col} TIMESTAMP DEFAULT CURRENT_TIMESTAMP")
                elif col == 'file_name':
                    c.execute("ALTER TABLE wrong_book ADD COLUMN file_name TEXT")

        conn.commit()
        return len(missing_columns) == 0
    except Exception as e:
        print(f"数据库结构验证失败: {e}")
        return False
    finally:
        conn.close()


def add_to_wrong_book(row, file_name=None):
    """添加错题到数据库 (更新错误次数而非重复添加)"""
    question_text = row.get('题目', '')
    if not question_text:
        return False

    # 关键修复：错题重练模式下，应该使用原题库的文件名
    # 如果当前处于错题重练模式，尝试从row中获取原文件名
    actual_file_name = file_name

    # 检查是否有原题库信息
    if st.session_state.get('review_mode', False) and '_file_name' in row:
        # 错题重练模式下，使用原错题记录的文件名
        actual_file_name = row.get('_file_name', file_name)
    elif '_file_name' in row and row['_file_name']:
        # 普通错题重练场景，使用原文件名
        actual_file_name = row.get('_file_name')

    # 确保不会使用"错题本"作为文件名
    if actual_file_name == "错题本" and '_original_file_name' in row:
        actual_file_name = row.get('_original_file_name', file_name)

    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        # 查找是否已存在相同题目（考虑文件名）
        if actual_file_name:
            c.execute("""
                SELECT id, error_count FROM wrong_book 
                WHERE question = ? AND file_name = ?
            """, (question_text, actual_file_name))
        else:
            c.execute("""
                SELECT id, error_count FROM wrong_book 
                WHERE question = ? AND (file_name IS NULL OR file_name = '')
            """, (question_text,))

        exists = c.fetchone()

        if not exists:
            # 新错题 - 插入记录
            row_dict = row.to_dict() if hasattr(row, 'to_dict') else dict(row)
            row_json = json.dumps(row_dict, ensure_ascii=False)

            # 保存原文件名信息
            if '_original_file_name' in row:
                actual_file_name = row['_original_file_name']

            c.execute("""
                INSERT INTO wrong_book 
                (question, question_type, full_data, file_name, 
                 error_count, first_wrong_time, last_wrong_time)
                VALUES (?, ?, ?, ?, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """, (question_text, row.get('题型', '未知'), row_json, actual_file_name))
            conn.commit()
            return True
        else:
            # 已存在 - 更新错误次数和时间
            q_id, error_count = exists
            c.execute("""
                UPDATE wrong_book 
                SET error_count = ?, last_wrong_time = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (error_count + 1, q_id))
            conn.commit()
            return False  # 返回False表示更新而非新增
    except Exception as e:
        print(f"添加错题失败: {e}")
        return False
    finally:
        conn.close()


def get_wrong_questions(limit: int = 100, file_filter: str = None,
                        sort_by: str = 'error_count',
                        error_count_filter: tuple = None) -> List[Dict]:
    """获取所有错题，可按照文件名、错误次数过滤和排序"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        # 构建查询条件
        conditions = []
        params = []

        if file_filter:
            conditions.append("file_name = ?")
            params.append(file_filter)

        # 添加错误次数筛选条件
        if error_count_filter:
            min_errors, max_errors = error_count_filter
            conditions.append("error_count >= ? AND error_count <= ?")
            params.extend([min_errors, max_errors])

        where_clause = " AND ".join(conditions) if conditions else "1=1"

        # 根据排序参数决定排序方式
        if sort_by == 'error_count':
            order_by = "error_count DESC, last_wrong_time DESC"
        elif sort_by == 'recent':
            order_by = "last_wrong_time DESC"
        elif sort_by == 'first_wrong':
            order_by = "first_wrong_time ASC"
        elif sort_by == 'error_count_random':
            # 新排序方式：按错误次数降序，相同错误次数随机排序
            order_by = "error_count DESC, RANDOM()"
        elif sort_by == 'recent_random':
            # 按最近错误时间降序，相同时间随机排序
            order_by = "last_wrong_time DESC, RANDOM()"
        elif sort_by == 'random':
            # 完全随机排序
            order_by = "RANDOM()"
        else:
            order_by = "error_count DESC, last_wrong_time DESC"

        query = f"""
            SELECT id, full_data, file_name, added_time, 
                   error_count, first_wrong_time, last_wrong_time
            FROM wrong_book 
            WHERE {where_clause}
            ORDER BY {order_by}
            LIMIT ?
        """

        params.append(limit)

        c.execute(query, params)
        rows = c.fetchall()

        data_list = []
        for r in rows:
            q_id = r[0]
            q_data = json.loads(r[1])
            q_data['_db_id'] = q_id
            q_data['_file_name'] = r[2]
            q_data['_added_time'] = r[3]

            # 获取额外的字段
            q_data['_error_count'] = r[4]
            q_data['_first_wrong_time'] = r[5]
            q_data['_last_wrong_time'] = r[6]

            data_list.append(q_data)

        return data_list
    except Exception as e:
        print(f"获取错题失败: {e}")
        return []
    finally:
        conn.close()


def get_wrong_book_files():
    """获取错题本中所有不同的文件名（排除'错题本'）"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        # 排除文件名为"错题本"的记录
        c.execute("""
            SELECT DISTINCT file_name FROM wrong_book 
            WHERE file_name IS NOT NULL 
            AND file_name != '' 
            AND file_name != '错题本'
            ORDER BY file_name
        """)
        rows = c.fetchall()
        return [row[0] for row in rows if row[0]]
    except Exception as e:
        print(f"获取错题本文件列表失败: {e}")
        return []
    finally:
        conn.close()


def delete_wrong_question(q_id: int) -> bool:
    """根据ID删除错题"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        c.execute("DELETE FROM wrong_book WHERE id = ?", (q_id,))
        conn.commit()
        return c.rowcount > 0
    except Exception as e:
        print(f"删除错题失败: {e}")
        return False
    finally:
        conn.close()


def clear_wrong_book(file_name: str = None) -> bool:
    """清空错题本，可选择按文件名清空"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        if file_name:
            c.execute("DELETE FROM wrong_book WHERE file_name = ?", (file_name,))
        else:
            c.execute("DELETE FROM wrong_book")

        conn.commit()
        return True
    except Exception as e:
        print(f"清空错题本失败: {e}")
        return False
    finally:
        conn.close()


def clear_wrong_book_by_filter(file_filter: str = None, question_types: List[str] = None):
    """按筛选条件清空错题本"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        # 构建查询条件
        conditions = []
        params = []

        if file_filter and file_filter != '全部':
            conditions.append("file_name = ?")
            params.append(file_filter)

        if question_types:
            # 首先获取所有符合条件的错题，然后逐个检查题型
            query = "SELECT id, full_data FROM wrong_book"
            if conditions:
                query += " WHERE " + " AND ".join(conditions)

            c.execute(query, params)
            rows = c.fetchall()

            # 过滤出符合题型条件的错题ID
            delete_ids = []
            for r in rows:
                q_id = r[0]
                q_data = json.loads(r[1])
                q_type = q_data.get('题型', '')

                if q_type in question_types:
                    delete_ids.append(q_id)

            # 批量删除
            if delete_ids:
                placeholders = ','.join(['?'] * len(delete_ids))
                c.execute(f"DELETE FROM wrong_book WHERE id IN ({placeholders})", delete_ids)
                conn.commit()
                return len(delete_ids)
            else:
                return 0
        else:
            # 没有题型筛选条件，直接删除
            where_clause = " AND ".join(conditions) if conditions else "1=1"
            query = f"DELETE FROM wrong_book WHERE {where_clause}"
            c.execute(query, params)
            conn.commit()
            return c.rowcount
    except Exception as e:
        print(f"按筛选条件清空错题本失败: {e}")
        return 0
    finally:
        conn.close()


def save_study_stats(total_questions: int, correct_answers: int, total_time: int):
    """保存学习统计数据"""
    if total_questions == 0:
        return

    accuracy = correct_answers / total_questions * 100 if total_questions > 0 else 0

    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        # 更新今日记录或插入新记录
        c.execute(""" 
            INSERT OR REPLACE INTO study_stats (date, total_questions, correct_answers, total_time, accuracy)
            VALUES (DATE('now'), ?, ?, ?, ?)
        """, (total_questions, correct_answers, total_time, accuracy))

        conn.commit()
        print(f"学习统计已保存: {total_questions}题, 正确{correct_answers}题, 用时{total_time}秒")
    except Exception as e:
        print(f"保存学习统计失败: {e}")
    finally:
        conn.close()


def calculate_total_time():
    """统一计算总时长"""
    total_time = 0

    # 如果有最终记录的时间，使用它
    if hasattr(st.session_state, 'final_quiz_time') and st.session_state.final_quiz_time:
        total_time = st.session_state.final_quiz_time
    # 如果有开始时间和当前时间
    elif hasattr(st.session_state, 'quiz_start_time') and st.session_state.quiz_start_time:
        if hasattr(st.session_state, 'quiz_end_time') and st.session_state.quiz_end_time:
            total_time = st.session_state.quiz_end_time - st.session_state.quiz_start_time
        else:
            total_time = time.time() - st.session_state.quiz_start_time
    # 否则从答题结果中累加
    elif hasattr(st.session_state, 'question_results') and st.session_state.question_results:
        total_time = sum(r.get('time', 0) for r in st.session_state.question_results)

    return total_time


def save_study_stats_with_consistent_time(total_questions, correct_answers):
    """使用统一的时间计算方法保存学习统计"""
    total_time = calculate_total_time()
    save_study_stats(total_questions, correct_answers, int(total_time))


def get_study_history(days: int = 7) -> pd.DataFrame:
    """获取学习历史数据 - 修复版"""
    conn = sqlite3.connect(DB_FILE)

    try:
        # 检查study_stats表是否存在
        c = conn.cursor()
        c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='study_stats'")
        if not c.fetchone():
            print("study_stats表不存在")
            return pd.DataFrame()

        query = """
            SELECT date, total_questions, correct_answers, total_time, accuracy
            FROM study_stats
            WHERE date >= DATE('now', ?)
            ORDER BY date ASC
        """
        df = pd.read_sql_query(query, conn, params=(f'-{days} days',))
        print(f"获取到 {len(df)} 条学习记录")
        return df
    except Exception as e:
        print(f"获取学习历史失败: {e}")
        return pd.DataFrame()
    finally:
        conn.close()


def get_daily_summary():
    """获取每日学习汇总数据（用于图表）"""
    conn = sqlite3.connect(DB_FILE)

    try:
        # 检查study_stats表是否存在
        c = conn.cursor()
        c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='study_stats'")
        if not c.fetchone():
            return pd.DataFrame()

        # 获取最近30天的数据，按日期升序排列
        query = """
            SELECT date, 
                   SUM(total_questions) as total_questions,
                   SUM(correct_answers) as correct_answers,
                   SUM(total_time) as total_time,
                   AVG(accuracy) as accuracy
            FROM study_stats
            WHERE date >= DATE('now', '-30 days')
            GROUP BY date
            ORDER BY date ASC
        """
        df = pd.read_sql_query(query, conn)

        # 确保有日期列
        if not df.empty and 'date' in df.columns:
            df['date'] = pd.to_datetime(df['date'])

        return df
    except Exception as e:
        print(f"获取每日汇总失败: {e}")
        return pd.DataFrame()
    finally:
        conn.close()


# --- 题库管理功能 ---
def calculate_file_hash(df):
    """计算DataFrame的哈希值，用于去重"""
    # 将DataFrame转换为字符串并计算MD5
    df_string = df.to_csv(index=False).encode('utf-8')
    return hashlib.md5(df_string).hexdigest()


def save_question_bank(df, file_name, bank_name=None):
    """保存题库到数据库"""
    if df is None or df.empty:
        return None

    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        # 计算文件哈希值
        file_hash = calculate_file_hash(df)

        # 检查是否已存在相同题库
        c.execute("SELECT id FROM question_banks WHERE file_hash = ?", (file_hash,))
        exists = c.fetchone()

        if exists:
            # 更新最后使用时间
            c.execute("UPDATE question_banks SET last_used_time = CURRENT_TIMESTAMP WHERE id = ?", (exists[0],))
            conn.commit()
            return exists[0]

        # 计算题型分布
        type_counts = {}
        if '题型' in df.columns:
            for q_type, count in df['题型'].value_counts().items():
                type_counts[q_type] = count

        # 插入新题库
        if not bank_name:
            bank_name = file_name.split('.')[0]

        c.execute("""
            INSERT INTO question_banks 
            (bank_name, file_name, file_hash, total_questions, question_types, is_active)
            VALUES (?, ?, ?, ?, ?, 0)
        """, (bank_name, file_name, file_hash, len(df), json.dumps(type_counts)))

        bank_id = c.lastrowid

        # 保存题目到题库题目表
        for _, row in df.iterrows():
            question_hash = hashlib.md5(str(row.get('题目', '')).encode('utf-8')).hexdigest()
            question_data = json.dumps(row.to_dict(), ensure_ascii=False)
            c.execute("""
                INSERT INTO bank_questions (bank_id, question_hash, question_data)
                VALUES (?, ?, ?)
            """, (bank_id, question_hash, question_data))

        conn.commit()
        return bank_id
    except Exception as e:
        print(f"保存题库失败: {e}")
        return None
    finally:
        conn.close()


def get_all_question_banks():
    """获取所有题库"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        c.execute("""
            SELECT id, bank_name, file_name, total_questions, 
                   question_types, import_time, last_used_time, is_active
            FROM question_banks 
            ORDER BY last_used_time DESC
        """)

        rows = c.fetchall()
        banks = []
        for r in rows:
            bank = {
                'id': r[0],
                'bank_name': r[1],
                'file_name': r[2],
                'total_questions': r[3],
                'question_types': json.loads(r[4]) if r[4] else {},
                'import_time': r[5],
                'last_used_time': r[6],
                'is_active': r[7]
            }
            banks.append(bank)

        return banks
    except Exception as e:
        print(f"获取题库失败: {e}")
        return []
    finally:
        conn.close()


def activate_question_bank(bank_id):
    """激活指定题库"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        # 先取消所有题库的激活状态
        c.execute("UPDATE question_banks SET is_active = 0")

        # 激活指定题库
        c.execute("UPDATE question_banks SET is_active = 1, last_used_time = CURRENT_TIMESTAMP WHERE id = ?",
                  (bank_id,))

        conn.commit()
        return True
    except Exception as e:
        print(f"激活题库失败: {e}")
        return False
    finally:
        conn.close()


def get_active_question_bank():
    """获取当前激活的题库"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        c.execute("""
            SELECT id, bank_name, file_name, total_questions, question_types
            FROM question_banks 
            WHERE is_active = 1
            LIMIT 1
        """)

        row = c.fetchone()
        if row:
            return {
                'id': row[0],
                'bank_name': row[1],
                'file_name': row[2],
                'total_questions': row[3],
                'question_types': json.loads(row[4]) if row[4] else {}
            }
        return None
    except Exception as e:
        print(f"获取激活题库失败: {e}")
        return None
    finally:
        conn.close()


def load_questions_from_bank(bank_id):
    """从题库加载题目"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        c.execute("""
            SELECT question_data FROM bank_questions 
            WHERE bank_id = ?
        """, (bank_id,))

        rows = c.fetchall()
        questions = []
        for r in rows:
            questions.append(json.loads(r[0]))

        return pd.DataFrame(questions)
    except Exception as e:
        print(f"加载题库题目失败: {e}")
        return pd.DataFrame()
    finally:
        conn.close()


def delete_question_bank(bank_id):
    """删除题库"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        # 检查是否是当前激活的题库
        c.execute("SELECT is_active FROM question_banks WHERE id = ?", (bank_id,))
        row = c.fetchone()

        if row and row[0] == 1:
            st.error("无法删除当前正在使用的题库")
            return False

        # 删除题库（关联题目会自动删除，因为有外键约束）
        c.execute("DELETE FROM question_banks WHERE id = ?", (bank_id,))
        conn.commit()

        return c.rowcount > 0
    except Exception as e:
        print(f"删除题库失败: {e}")
        return False
    finally:
        conn.close()


# --- 学习进度管理功能 ---
def save_study_progress(bank_id, practice_mode, current_index, question_results, total_questions, is_completed=False):
    """保存学习进度"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        # 检查是否已有进度记录
        c.execute("""
            SELECT id FROM study_progress 
            WHERE bank_id = ? AND practice_mode = ? AND is_completed = 0
        """, (bank_id, practice_mode))

        existing = c.fetchone()

        if existing:
            # 更新现有记录
            c.execute("""
                UPDATE study_progress 
                SET current_index = ?, question_results = ?, last_update = CURRENT_TIMESTAMP,
                    is_completed = ?, total_questions = ?
                WHERE id = ?
            """, (current_index, json.dumps(question_results), 1 if is_completed else 0, total_questions, existing[0]))
        else:
            # 插入新记录
            c.execute("""
                INSERT INTO study_progress 
                (bank_id, practice_mode, current_index, question_results, start_time, total_questions, is_completed)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, ?, ?)
            """, (bank_id, practice_mode, current_index, json.dumps(question_results), total_questions,
                  1 if is_completed else 0))

        conn.commit()
        return True
    except Exception as e:
        print(f"保存学习进度失败: {e}")
        return False
    finally:
        conn.close()


def get_study_progress(bank_id, practice_mode):
    """获取学习进度"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        c.execute("""
            SELECT id, current_index, question_results, start_time, total_questions
            FROM study_progress 
            WHERE bank_id = ? AND practice_mode = ? AND is_completed = 0
            ORDER BY last_update DESC
            LIMIT 1
        """, (bank_id, practice_mode))

        row = c.fetchone()
        if row:
            progress_id, current_index, question_results_json, start_time, total_questions = row
            question_results = json.loads(question_results_json) if question_results_json else []
            return {
                'id': progress_id,
                'current_index': current_index,
                'question_results': question_results,
                'start_time': start_time,
                'total_questions': total_questions
            }
        return None
    except Exception as e:
        print(f"获取学习进度失败: {e}")
        return None
    finally:
        conn.close()


def get_all_study_progress():
    """获取所有未完成的学习进度"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        c.execute("""
            SELECT sp.id, sp.bank_id, sp.practice_mode, sp.current_index, 
                   sp.total_questions, sp.start_time, sp.last_update,
                   sp.question_results,  -- 添加这一行
                   qb.bank_name, qb.file_name
            FROM study_progress sp
            JOIN question_banks qb ON sp.bank_id = qb.id
            WHERE sp.is_completed = 0
            ORDER BY sp.last_update DESC
        """)

        rows = c.fetchall()
        progress_list = []
        for r in rows:
            progress = {
                'id': r[0],
                'bank_id': r[1],
                'practice_mode': r[2],
                'current_index': r[3],
                'total_questions': r[4],
                'start_time': r[5],
                'last_update': r[6],
                'question_results': json.loads(r[7]) if r[7] else [],  # 添加这一行
                'bank_name': r[8],
                'file_name': r[9]
            }
            progress_list.append(progress)

        return progress_list
    except Exception as e:
        print(f"获取所有学习进度失败: {e}")
        return []
    finally:
        conn.close()


def mark_progress_completed(progress_id):
    """标记进度为已完成"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        c.execute("""
            UPDATE study_progress 
            SET is_completed = 1, last_update = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (progress_id,))

        conn.commit()
        return c.rowcount > 0
    except Exception as e:
        print(f"标记进度完成失败: {e}")
        return False
    finally:
        conn.close()


def delete_study_progress(progress_id):
    """删除学习进度"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    try:
        c.execute("DELETE FROM study_progress WHERE id = ?", (progress_id,))
        conn.commit()
        return c.rowcount > 0
    except Exception as e:
        print(f"删除学习进度失败: {e}")
        return False
    finally:
        conn.close()


# 初始化数据库
init_db()
# --- 页面配置 ---
st.set_page_config(
    page_title="智能刷题系统 Pro",
    layout="wide",
    initial_sidebar_state="expanded",
    menu_items={
        'Get Help': 'https://github.com/your-repo',
        'Report a bug': 'https://github.com/your-repo/issues',
        'About': '智能刷题系统 v3.5'
    }
)


# --- Session 状态初始化 ---
def init_session_state():
    defaults = {
        'current_index': 0,
        'show_result': False,
        'user_answer': None,
        'data': None,
        'original_data': None,
        'data_cleaned': False,
        'current_file_name': None,
        'column_mapping': {},
        'show_column_mapper': False,
        'mapping_warnings': [],
        'mapping_errors': [],
        'show_exit_confirm': False,
        # 新增：键盘控制防抖相关
        'last_submit_time': 0,
        'last_keyboard_time': 0,

        # 新增：幻影按钮相关
        'phantom_buttons_created': False,
        # 刷题设置
        'random_mode': False,
        'selected_types': [],
        'question_count': 20,
        'random_indices': [],
        'shuffle_mode': False,

        # 计时与状态
        'question_start_time': None,
        'time_limit': 30,
        'question_results': [],
        'quiz_completed': False,
        'quiz_active': False,
        'quiz_start_time': None,
        'quiz_end_time': None,

        # UI控制
        'sidebar_collapsed': False,
        'auto_timeout': False,
        'option_columns_count': 4,
        'preview_page': 0,
        'preview_page_size': 5,

        # 错题本模式
        'review_mode': False,
        'wrong_book_pagination': 1,
        'wrong_book_page_size': 10,
        'wrong_book_filter': None,
        'wrong_book_sort': 'error_count',
        'wrong_book_sort_display': '错误次数',  # 新增：排序方式显示值

        # 导航状态
        'current_page': 'dashboard',
        'practice_mode': None,
        'import_step': 'upload',

        # 结算页面控制
        'force_exit_results': False,
        'final_quiz_time': None,

        # 新增：题型分析结果
        'type_analysis': None,

        # 新增：当前题库信息
        'current_bank_name': None,
        'current_bank_file': None,
        'current_bank_id': None,

        # 新增：错题本练习前保存的原题库信息
        'original_bank_before_review': None,

        # 新增：错题本随机模式
        'wrong_book_random_mode': False,

        # 新增：错题本选中的文件列表
        'wrong_book_selected_files': [],

        # 新增：导入状态重置标记
        'file_uploaded': False,

        # 新增：答题卡显示控制
        'show_answer_card': False,

        # 新增：学习进度相关
        'continue_progress': False,
        'current_progress_id': None,

        # 新增：键盘控制相关
        'keyboard_control': True,
        'keyboard_focus_index': 0,
        'keyboard_selected_option': None,

        # 新增：答题卡跳转
        'jump_to_question': None,
        'show_answer_card_detail': False,

        # 新增：测试映射结果显示控制
        'show_test_mapping_result': False,
        'test_mapping_df': None,

        # 新增：顺序刷题索引队列
        'quiz_queue_indices': None,
        'original_data_backup': None,  # 备份原始数据

        # 新增：庆祝状态
        'celebration_shown': False,  # 控制气球特效
    }

    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


# --- 新增：幻影按钮回调函数 ---
def phantom_option_callback(option_index):
    """幻影按钮：数字键1-6选择选项 - 增强边界检查"""
    if st.session_state.get('show_result', False):
        return  # 解析界面不响应

    if not st.session_state.get('quiz_active', False):
        return  # 非答题状态

    # 获取当前题目
    row, _ = get_current_question_and_total()
    if row is None:
        return

    q_type = row.get('题型', '单选题')

    # 防重复触发检查（解决第6个问题）
    current_time = time.time()
    last_key_time = st.session_state.get('last_keyboard_time', 0)
    if current_time - last_key_time < 0.1:  # 100ms防抖
        return
    st.session_state.last_keyboard_time = current_time

    # 检查选项索引是否有效
    valid_option_indices = []
    for i in range(6):
        option_letter = chr(65 + i)
        option_col = f'选项{option_letter}'
        if option_col in row and str(row[option_col]).strip():
            valid_option_indices.append(i)

    # 判断题特殊处理
    if q_type == '判断题':
        valid_option_indices = [0, 1]  # 只有A和B

    # 检查是否超出有效范围
    if option_index not in valid_option_indices:
        print(f"DEBUG: 选项{option_index + 1}无效，有效选项为: {[i + 1 for i in valid_option_indices]}")
        # 显示错误反馈
        show_keyboard_error_feedback(f"无效选项 {option_index + 1}")
        return

    # 原有的选项处理逻辑
    if q_type in ['单选题', '判断题']:
        # 获取选项字母
        option_letter = chr(65 + option_index)

        # 构建选项文本（与UI一致）
        option_text = f"{option_letter}. {row[f'选项{option_letter}']}"

        # 更新session_state
        st.session_state.user_answer = option_letter

        # 更新对应的radio组件状态
        radio_key = f"q_{st.session_state.current_index}"
        st.session_state[radio_key] = option_text

        print(f"DEBUG: 幻影选项 {option_letter} 已选择")

    elif q_type == '多选题':
        # 多选逻辑
        option_letter = chr(65 + option_index)
        checkbox_key = f"mq_{option_letter}_{st.session_state.current_index}"

        # 切换选中状态
        current_state = st.session_state.get(checkbox_key, False)
        new_state = not current_state
        st.session_state[checkbox_key] = new_state

        # 更新用户答案（组合所有选中选项）
        selected_letters = []
        for i in range(6):
            letter = chr(65 + i)
            key = f"mq_{letter}_{st.session_state.current_index}"
            if st.session_state.get(key, False):
                selected_letters.append(letter)

        st.session_state.user_answer = ''.join(sorted(selected_letters))
        print(f"DEBUG: 多选选项 {option_letter} 切换，当前选择: {st.session_state.user_answer}")


def phantom_enter_callback():
    """幻影按钮：Enter键提交答案"""
    if st.session_state.get('show_result', False):
        return  # 解析界面不响应

    if not st.session_state.get('quiz_active', False):
        return

    # 获取当前题目
    row, _ = get_current_question_and_total()
    if row is None:
        return

    # 防重复提交检查
    if hasattr(st.session_state, 'last_submit_time'):
        current_time = time.time()
        if current_time - st.session_state.last_submit_time < 0.3:  # 300ms防抖
            return
        st.session_state.last_submit_time = current_time
    else:
        st.session_state.last_submit_time = time.time()

    # 调用现有的提交逻辑
    submit_answer_action(row)
    print(f"DEBUG: Enter键提交，用户答案: {st.session_state.user_answer}")


def show_keyboard_error_feedback(message):
    """显示键盘操作错误反馈（解决第6个问题）"""
    js_code = f"""
    <script>
    (function() {{
        const doc = window.parent.document;

        // 移除现有的错误提示
        const existingError = doc.getElementById('keyboard-error-hint');
        if (existingError) {{
            existingError.remove();
        }}

        // 创建错误提示
        const errorDiv = document.createElement('div');
        errorDiv.id = 'keyboard-error-hint';
        errorDiv.innerHTML = `
            <div style="
                position: fixed;
                top: 80px;
                right: 30px;
                background: rgba(244, 67, 54, 0.9);
                color: white;
                padding: 8px 15px;
                border-radius: 15px;
                font-size: 13px;
                font-weight: bold;
                z-index: 99999;
                box-shadow: 0 4px 12px rgba(0,0,0,0.2);
                backdrop-filter: blur(5px);
                animation: fadeInOut 1s ease-in-out;
                border: 1px solid rgba(255,255,255,0.2);
            ">
                ⚠️ {message}
            </div>
        `;

        // 添加动画
        const style = document.createElement('style');
        style.textContent = `
            @keyframes fadeInOut {{
                0% {{ opacity: 0; transform: translateY(-20px); }}
                20% {{ opacity: 1; transform: translateY(0); }}
                80% {{ opacity: 1; transform: translateY(0); }}
                100% {{ opacity: 0; transform: translateY(-20px); }}
            }}
        `;

        doc.head.appendChild(style);
        doc.body.appendChild(errorDiv);

        // 1.5秒后自动移除
        setTimeout(() => {{
            if (errorDiv.parentNode) {{
                errorDiv.parentNode.removeChild(errorDiv);
            }}
        }}, 1500);
    }})();
    </script>
    """
    components.html(js_code, height=0)

# --- 新增：智能导航辅助函数（解决第1、2、3个问题） ---
def is_question_answered(question_index):
    """检查指定索引的题目是否已经答题"""
    # 检查question_results中是否有该索引的记录
    for result in st.session_state.question_results:
        if result['index'] == question_index:
            return True, result
    return False, None


def get_original_question_index(result_index):
    """根据结果索引获取原始题目索引（解决第3个问题）"""
    if hasattr(st.session_state, 'random_mode') and st.session_state.random_mode:
        # 随机模式：使用random_indices映射
        if hasattr(st.session_state, 'random_indices') and result_index < len(st.session_state.random_indices):
            return st.session_state.random_indices[result_index]
    elif hasattr(st.session_state, 'quiz_queue_indices') and st.session_state.quiz_queue_indices:
        # 顺序模式：使用队列映射
        if result_index < len(st.session_state.quiz_queue_indices):
            return st.session_state.quiz_queue_indices[result_index]
    # 默认返回原始索引
    return result_index


def phantom_prev_callback():
    """幻影按钮：向左键上一题（智能回顾）"""
    if not st.session_state.get('quiz_active', False):
        return

    # 检查上一题是否存在
    if st.session_state.current_index <= 0:
        print("DEBUG: 已经是第一题，无法上一题")
        return

    target_index = st.session_state.current_index - 1

    # 检查目标题目是否已答题
    is_answered, result = is_question_answered(target_index)

    if is_answered:
        # 已答题：切换到该题并显示解析
        st.session_state.current_index = target_index
        st.session_state.show_result = True
        st.session_state.user_answer = result['user']

        print(f"DEBUG: 切换到已答题目的上一题 {target_index}")
    else:
        # 未答题：根据模式决定是否可以切换
        # 顺序模式：不允许跳转到未答的上一题
        # 随机模式：可以切换到任何题目
        if (not st.session_state.random_mode and
                not st.session_state.review_mode):
            print("DEBUG: 顺序模式下不能跳转到未答题的上一题")
            return

        st.session_state.current_index = target_index
        st.session_state.show_result = False
        st.session_state.user_answer = None
        start_question_timer()
        print(f"DEBUG: 切换到未答题的上一题 {target_index}")


def phantom_next_callback():
    """幻影按钮：向右键下一题（智能导航）"""
    if not st.session_state.get('quiz_active', False):
        return

    # 获取总题数
    if st.session_state.random_mode:
        total_q = len(st.session_state.random_indices)
    elif hasattr(st.session_state, 'quiz_queue_indices'):
        total_q = len(st.session_state.quiz_queue_indices)
    else:
        total_q = len(st.session_state.data)

    # 检查是否可以下一题
    if st.session_state.current_index >= total_q - 1:
        print("DEBUG: 已经是最后一题")
        return

    target_index = st.session_state.current_index + 1

    # 检查目标题目是否已答题
    is_answered, result = is_question_answered(target_index)

    if is_answered:
        # 已答题：切换到该题并显示解析
        st.session_state.current_index = target_index
        st.session_state.show_result = True
        st.session_state.user_answer = result['user']
        print(f"DEBUG: 切换到已答题目的下一题 {target_index}")
    else:
        # 未答题：切换到新题目
        # 检查当前题是否已提交（防止跳过未答的题）
        if not st.session_state.show_result:
            print("DEBUG: 当前题未提交，不能下一题")
            return

        st.session_state.current_index = target_index
        st.session_state.show_result = False
        st.session_state.user_answer = None
        start_question_timer()
        print(f"DEBUG: 切换到未答题的下一题 {target_index}")



# --- 新增：状态同步辅助函数 ---
def get_current_question_and_total():
    """获取当前题目和总题数 - 更新版"""
    if st.session_state.data is None:
        return None, 0

    df = st.session_state.data

    if st.session_state.random_mode:
        if not hasattr(st.session_state, 'random_indices') or st.session_state.current_index >= len(
                st.session_state.random_indices):
            return None, 0

        curr_idx = st.session_state.random_indices[st.session_state.current_index]
        row = df.loc[curr_idx]
        total_q = len(st.session_state.random_indices)

    elif st.session_state.review_mode:
        if st.session_state.current_index >= len(df):
            return None, 0

        row = df.iloc[st.session_state.current_index]
        total_q = len(df)

    else:
        # 顺序刷题模式
        if hasattr(st.session_state, 'quiz_queue_indices') and st.session_state.quiz_queue_indices:
            if st.session_state.current_index >= len(st.session_state.quiz_queue_indices):
                st.session_state.current_index = len(st.session_state.quiz_queue_indices) - 1

            original_idx = st.session_state.quiz_queue_indices[st.session_state.current_index]
            row = df.loc[original_idx]
            total_q = len(st.session_state.quiz_queue_indices)
        else:
            # 回退逻辑
            if st.session_state.current_index >= len(df):
                return None, 0

            row = df.iloc[st.session_state.current_index]
            total_q = len(df)

    return row, total_q


def update_multiple_choice_answer():
    """更新多选题的用户答案（基于checkbox状态）"""
    selected_letters = []
    for i in range(6):
        letter = chr(65 + i)
        key = f"mq_{letter}_{st.session_state.current_index}"
        if st.session_state.get(key, False):
            selected_letters.append(letter)

    st.session_state.user_answer = ''.join(sorted(selected_letters))

# --- 模板下载功能 ---
def create_template_download():
    """创建包含题号和题型列的综合模板"""

    # 创建综合模板（包含所有题型示例，6个选项列A-F）
    full_template_data = {
        '题号': [1, 2, 3, 4],
        '题型': ['单选题', '多选题', '判断题', '填空题'],
        '题目': [
            'Python是一种什么样的语言？',
            '下列哪些是Python的特点？',
            'Python是编译型语言吗？',
            'Python的创始人是____'
        ],
        '答案': [
            'A',
            'ABC',
            'B',
            'Guido van Rossum'
        ],
        '选项A': [
            '一种高级编程语言',
            '简单易学',
            '正确',
            ''
        ],
        '选项B': [
            '一种数据库系统',
            '开源免费',
            '错误',
            ''
        ],
        '选项C': [
            '一种操作系统',
            '跨平台',
            '',
            ''
        ],
        '选项D': [
            '一种硬件设备',
            '编译型语言',
            '',
            ''
        ],
        '选项E': [
            '',
            '',
            '',
            ''
        ],
        '选项F': [
            '',
            '',
            '',
            ''
        ],
        '解析': [
            'Python是一种解释型、面向对象、动态数据类型的高级程序设计语言',
            'Python是解释型语言，不是编译型语言',
            'Python是解释型语言，不是编译型语言',
            'Guido van Rossum于1989年发明Python'
        ]
    }

    # 创建DataFrame
    template_df = pd.DataFrame(full_template_data)

    # 确保列顺序：题号，题型，题目，答案，选项A-F，解析
    column_order = ['题号', '题型', '题目', '答案', '选项A', '选项B', '选项C',
                    '选项D', '选项E', '选项F', '解析']

    # 只保留实际存在的列
    column_order = [col for col in column_order if col in template_df.columns]

    return template_df[column_order]


def download_template(template_df, template_name="综合题库模板"):
    """提供模板下载"""
    csv = template_df.to_csv(index=False, encoding='utf-8-sig')
    b64 = base64.b64encode(csv.encode()).decode()
    href = f'<a href="data:file/csv;base64,{b64}" download="{template_name}.csv" style="text-decoration:none; color:inherit;">📥 {template_name}</a>'
    return href


# --- 数据处理工具 ---
def normalize_answer(answer):
    """统一答案格式"""
    if pd.isna(answer):
        return ''

    s = str(answer).strip()

    # 增强判断题映射
    judge_map = {
        # 正确/对的各种表示
        '正确': 'A', '对': 'A', '√': 'A', '是': 'A', 'TRUE': 'A', 'YES': 'A', 'T': 'A',
        '正确✓': 'A', '√正确': 'A', '对✓': 'A', '✓': 'A', '对√': 'A', '是✓': 'A',
        '正确的': 'A', '对的': 'A', '是的': 'A', '真': 'A', '真确': 'A', '正确无误': 'A',

        # 错误/错的各种表示
        '错误': 'B', '错': 'B', '×': 'B', '否': 'B', 'FALSE': 'B', 'NO': 'B', 'F': 'B',
        '错误×': 'B', '×错误': 'B', '错×': 'B', '错×': 'B', '否×': 'B',
        '错误的': 'B', '错的': 'B', '不是': 'B', '不对': 'B', '不': 'B', '不正确': 'B',
    }

    # 先检查整个字符串是否在映射中
    if s in judge_map:
        return judge_map[s]

    # 检查大写版本
    s_upper = s.upper()
    if s_upper in judge_map:
        return judge_map[s_upper]

    # 检查常见的中英文组合
    s_lower = s.lower()
    judge_patterns = {
        'true': 'A', 'yes': 'A', 't': 'A', 'right': 'A', 'correct': 'A',
        'false': 'B', 'no': 'B', 'f': 'B', 'wrong': 'B', 'incorrect': 'B'
    }

    if s_lower in judge_patterns:
        return judge_patterns[s_lower]

    # 移除括号和空格
    s_clean = re.sub(r'[()（）\s]', '', s_upper)

    # 提取所有有效字母并排序
    found = re.findall(r'[A-F]', s_clean)
    if found:
        return ''.join(sorted(set(found)))

    return s


def detect_all_question_types(row):
    """
    题型识别逻辑 - 基于题目特征的精确识别算法
    """
    q = str(row.get('题目', ''))
    a = str(row.get('答案', ''))

    # 0. 显式关键字匹配（最高优先级，但更精确）
    type_keywords = {
        '单选题': ['[单选]', '(单选)', '【单选】', '[单选题]', '（单选题）', '单选题', '单项选择', '单选', '单项'],
        '多选题': ['[多选]', '(多选)', '【多选】', '[多选题]', '（多选题）', '多选题', '多项选择', '多选', '多项',
                   '不定项'],
        '判断题': ['[判断]', '(判断)', '【判断】', '[判断题]', '（判断题）', '判断题', '判断正误', '判断'],
        '填空题': ['[填空]', '(填空)', '【填空】', '[填空题]', '（填空题）', '填空题', '填空']
    }

    for q_type, keywords in type_keywords.items():
        for keyword in keywords:
            if keyword in q:
                return q_type

    # 1. 检查有效选项数量和各选项内容
    valid_opts = 0
    opt_contents = {}
    for c in 'ABCDEF':
        opt_val = str(row.get(f'选项{c}', '')).strip()
        if opt_val and opt_val not in ['', 'nan', 'None']:
            valid_opts += 1
            opt_contents[c] = opt_val

    # 2. 答案特征分析
    norm_a = normalize_answer(a)

    # 3. 判断题识别（最严格的判断）
    if valid_opts == 2 and norm_a in ['A', 'B']:
        if 'A' in opt_contents and 'B' in opt_contents:
            opt_a = opt_contents['A']
            opt_b = opt_contents['B']

            judge_pairs = [
                ('正确', '错误'), ('对', '错'), ('√', '×'), ('是', '否'),
                ('True', 'False'), ('Yes', 'No'), ('对的', '错的'),
                ('正确无误', '错误明显'), ('正确✓', '错误×')
            ]

            for pair in judge_pairs:
                if (pair[0] in opt_a and pair[1] in opt_b) or (pair[1] in opt_a and pair[0] in opt_b):
                    return '判断题'

    # 4. 多选题识别 - 提前到填空题之前
    if len(norm_a) > 1 and all(char in 'ABCDEF' for char in norm_a):
        if valid_opts >= len(norm_a):
            answer_has_content = True
            for char in norm_a:
                if char not in opt_contents:
                    answer_has_content = False
                    break

            if answer_has_content:
                multi_keywords = ['哪些', '哪几个', '哪几项', '多选', '多项', '不止一个', '多个',
                                  '可以包括', '可能包括', '包括以下', '可能包括', '包含以下', '正确的有', '包括',
                                  '包含',
                                  '哪几项', '哪几个是', '哪些是']

                if any(keyword in q for keyword in multi_keywords):
                    return '多选题'

                for opt in opt_contents.values():
                    if '全选' in opt or '以上都是' in opt or '全部' in opt:
                        return '多选题'

                return '多选题'

    # 5. 填空题识别
    if valid_opts == 0:
        fill_patterns = [
            r'_{3,}',
            r'_{2,}',
            r'（\s*）',
            r'\(\s*\)',
            r'【\s*】',
            r'\[\s*\]',
        ]

        for pattern in fill_patterns:
            if re.search(pattern, q):
                return '填空题'

        if q.startswith('()') or q.startswith('（）'):
            if norm_a and norm_a in 'ABCDEF':
                return '单选题' if len(norm_a) == 1 else '多选题'
            else:
                return '填空题'

        if a and a.strip():
            return '填空题'

    # 6. 单选题识别
    if len(norm_a) == 1 and norm_a in 'ABCDEF' and valid_opts >= 2:
        if norm_a in opt_contents:
            return '单选题'

    # 7. 根据选项数量进行最后判断
    if valid_opts >= 2:
        return '单选题'
    elif valid_opts == 1:
        if norm_a and norm_a not in 'ABCDEF':
            return '填空题'
        else:
            return '单选题'
    else:
        return '填空题'


def clean_question_data(df, mapping):
    """数据清洗 - 优先使用题型映射列"""
    if df is None or df.empty:
        return pd.DataFrame()

    # 构建新DataFrame
    new_df = pd.DataFrame()

    # 标准列（包括题号、题型列）
    cols = ['题号', '题型', '题目', '答案', '解析'] + [f'选项{chr(65 + i)}' for i in
                                                       range(st.session_state.option_columns_count)]

    for std_col in cols:
        orig_col = mapping.get(std_col, '[不映射]')
        if orig_col != '[不映射]' and orig_col in df.columns:
            new_df[std_col] = df[orig_col]
        else:
            new_df[std_col] = ''

    # 清洗内容
    new_df = new_df.fillna('').astype(str)

    # 去除首尾空白字符
    for col in new_df.columns:
        new_df[col] = new_df[col].str.strip()

    # 标准化答案
    new_df['答案'] = new_df['答案'].apply(normalize_answer)

    # 题型处理
    if '题型' in new_df.columns:
        has_type_content = new_df['题型'].str.strip().ne('').any()
        if not has_type_content:
            print("题型列为空，使用算法识别题型")
            new_df['题型'] = new_df.apply(detect_all_question_types, axis=1)
        else:
            type_mapping = {
                '单选': '单选题', '单选题': '单选题', '单': '单选题', '单项': '单选题',
                '多选': '多选题', '多选题': '多选题', '多': '多选题', '多项': '多选题',
                '判断': '判断题', '判断题': '判断题', '判断正误': '判断题',
                '填空': '填空题', '填空题': '填空题', '填空': '填空题',
            }

            def normalize_question_type(q_type):
                q_type_str = str(q_type).strip()
                if not q_type_str:
                    return ''

                for key, value in type_mapping.items():
                    if key in q_type_str:
                        return value

                return q_type_str

            new_df['题型'] = new_df['题型'].apply(normalize_question_type)

            empty_mask = new_df['题型'].str.strip() == ''
            if empty_mask.any():
                print(f"发现 {empty_mask.sum()} 行题型为空，使用算法识别")
                new_df.loc[empty_mask, '题型'] = new_df[empty_mask].apply(detect_all_question_types, axis=1)
    else:
        print("没有题型列，使用算法识别题型")
        new_df['题型'] = new_df.apply(detect_all_question_types, axis=1)

    # 过滤无效行
    filtered_df = new_df[new_df['题目'].str.strip() != ''].reset_index(drop=True)

    # 如果题号列为空，生成题号
    if '题号' in filtered_df.columns:
        if filtered_df['题号'].str.strip().eq('').all():
            filtered_df['题号'] = range(1, len(filtered_df) + 1)

    # 进行题型分析
    if not filtered_df.empty:
        st.session_state.type_analysis = analyze_question_types(filtered_df)

    return filtered_df


def validate_data(df):
    """验证数据质量"""
    warnings = []

    if df.empty:
        warnings.append("数据为空")
        return warnings

    # 检查题目重复
    duplicates = df['题目'].duplicated().sum()
    if duplicates > 0:
        warnings.append(f"发现 {duplicates} 个重复题目")

    # 检查答案缺失
    missing_answers = df['答案'].str.strip().eq('').sum()
    if missing_answers > 0:
        warnings.append(f"发现 {missing_answers} 个题目缺少答案")

    # 检查题型分布
    if '题型' in df.columns:
        type_counts = df['题型'].value_counts()
        for q_type, count in type_counts.items():
            warnings.append(f"题型 '{q_type}': {count} 题")

    # 检查选项合理性
    for i in range(st.session_state.option_columns_count):
        option_col = f'选项{chr(65 + i)}'
        if option_col in df.columns:
            empty_options = df[option_col].str.strip().eq('').sum()
            if empty_options > 0 and empty_options < len(df):
                warnings.append(f"选项{chr(65 + i)} 有 {empty_options} 个为空")

    return warnings


def check_mapping_duplicates(mapping):
    """检查映射是否有重复"""
    errors = []

    # 获取所有映射的值（排除[不映射]）
    mapped_values = [v for v in mapping.values() if v != '[不映射]']

    # 检查重复映射
    from collections import Counter
    value_counts = Counter(mapped_values)
    duplicates = [value for value, count in value_counts.items() if count > 1]

    for dup in duplicates:
        fields = [k for k, v in mapping.items() if v == dup]
        errors.append(f"⚠️ 列 '{dup}' 被重复映射到: {', '.join(fields)}")

    # 检查必需字段是否映射
    required_fields = ['题目', '答案']
    for field in required_fields:
        if field not in mapping or mapping.get(field) == '[不映射]':
            errors.append(f"❌ 必需字段 '{field}' 未映射")

    return errors


def auto_match_columns(df_columns):
    """自动匹配列名"""
    mapping = {}
    df_columns_lower = [col.lower() for col in df_columns]

    # 常见列名模式 - 添加题号和题型列
    patterns = {
        '题号': ['题号', '序号', '编号', 'id', 'ID', '题目编号', '题目序号'],
        '题型': ['题型', '题目类型', '题目类别', '类型', 'question_type', 'type', '题型分类'],
        '题目': ['题目', '问题', 'question', '题干', '题目内容', '试题', '题目描述'],
        '答案': ['答案', 'answer', '正确答案', '参考答案', '标准答案', '答案内容'],
        '解析': ['解析', '讲解', 'explanation', '答案解析', '试题解析', '解析说明'],
    }

    # 添加选项模式
    for i in range(6):
        letter = chr(65 + i)
        patterns[f'选项{letter}'] = [f'选项{letter}', f'option{letter}', f'选择{letter}', f'{letter}', f'选项{i + 1}',
                                     f'选项 {letter}', f'Option{letter}', f'选择 {letter}']

    # 自动匹配
    for std_col, patterns_list in patterns.items():
        found = False
        for pattern in patterns_list:
            for idx, col in enumerate(df_columns):
                if pattern.lower() in col.lower():
                    mapping[std_col] = df_columns[idx]
                    found = True
                    break
            if found:
                break

        if not found and std_col in ['题目', '答案']:
            mapping[std_col] = df_columns[0] if df_columns else '[不映射]'
        elif not found:
            mapping[std_col] = '[不映射]'

    return mapping


# --- 题型分析工具 ---
def analyze_question_types(df):
    """分析题库题型分布，帮助调试识别问题"""
    if df is None or df.empty:
        return {}

    analysis = {
        'total': len(df),
        'type_counts': df['题型'].value_counts().to_dict(),
        'type_percentages': {},
        'sample_by_type': {},
        'detailed_stats': {},
        'potential_issues': []
    }

    # 计算百分比
    for q_type, count in analysis['type_counts'].items():
        analysis['type_percentages'][q_type] = (count / analysis['total']) * 100

    # 为每种题型抽取一个样本
    for q_type in df['题型'].unique():
        type_df = df[df['题型'] == q_type]
        if len(type_df) > 0:
            sample = type_df.iloc[0]
            analysis['sample_by_type'][q_type] = {
                '题目': sample['题目'][:100] + '...' if len(sample['题目']) > 100 else sample['题目'],
                '答案': sample['答案'],
                '有效选项数': sum(
                    1 for c in 'ABCDEF' if str(sample.get(f'选项{c}', '')).strip() not in ['', 'nan', 'None'])
            }
    # 详细统计
    for q_type in df['题型'].unique():
        type_df = df[df['题型'] == q_type]
        analysis['detailed_stats'][q_type] = {
            'count': len(type_df),
            'avg_answer_length': type_df['答案'].str.len().mean() if len(type_df) > 0 else 0,
            'has_explanation': type_df['解析'].str.strip().ne('').sum() if '解析' in type_df.columns else 0
        }

    # 检查潜在问题
    analysis['potential_issues'] = find_potential_misclassified(df)

    return analysis


def find_potential_misclassified(df):
    """查找可能被误判的题目"""
    issues = []

    for idx, row in df.iterrows():
        q = str(row.get('题目', ''))
        a = str(row.get('答案', ''))
        detected_type = row.get('题型', '未知')

        # 检查有效选项数量
        valid_opts = 0
        for c in 'ABCDEF':
            opt_val = str(row.get(f'选项{c}', '')).strip()
            if opt_val and opt_val not in ['', 'nan', 'None']:
                valid_opts += 1

        norm_a = normalize_answer(a)

        # 可能的误判情况
        issue = None

        # 情况1：被识别为填空题，但有选项和答案
        if detected_type == '填空题' and valid_opts > 0 and norm_a and all(char in 'ABCDEF' for char in norm_a):
            issue = f"第{idx + 1}行: 题目有选项和答案({norm_a})，但被识别为填空题"

        # 情况2：被识别为单选题，但答案有多个字母
        elif detected_type == '单选题' and len(norm_a) > 1 and all(char in 'ABCDEF' for char in norm_a):
            issue = f"第{idx + 1}行: 答案有多个字母({norm_a})，但被识别为单选题"

        # 情况3：被识别为多选题，但答案只有一个字母
        elif detected_type == '多选题' and len(norm_a) == 1:
            issue = f"第{idx + 1}行: 答案只有一个字母({norm_a})，但被识别为多选题"

        # 情况4：被识别为判断题，但有多个选项
        elif detected_type == '判断题' and valid_opts > 2:
            issue = f"第{idx + 1}行: 有{valid_opts}个选项，但被识别为判断题"

        if issue:
            q_preview = q[:50] + '...' if len(q) > 50 else q
            issue += f"\n      题目: {q_preview}"
            issues.append(issue)

    return issues


# --- 随机算法优化 ---
def generate_random_indices(df, count, selected_types):
    """生成混合比例且保证各题型覆盖的随机索引"""
    filtered_df = df[df['题型'].isin(selected_types)]
    if len(filtered_df) == 0:
        return []

    indices = []
    groups = filtered_df.groupby('题型')
    remaining_pool = []

    for name, group in groups:
        if not group.empty:
            picked = group.sample(1)
            indices.extend(picked.index.tolist())
            remaining_pool.extend(group.drop(picked.index).index.tolist())

    needed = count - len(indices)
    if needed > 0 and remaining_pool:
        if len(remaining_pool) >= needed:
            extra = random.sample(remaining_pool, needed)
            indices.extend(extra)
        else:
            indices.extend(remaining_pool)

    random.shuffle(indices)
    return indices


# --- 计时器与超时逻辑 ---
def start_question_timer():
    """开始当前题目的计时"""
    st.session_state.question_start_time = time.time()
    st.session_state.auto_timeout = False


def check_timeout_logic():
    """后端检查是否超时"""
    if (st.session_state.question_start_time and
            st.session_state.quiz_active and
            not st.session_state.show_result):

        elapsed = time.time() - st.session_state.question_start_time
        if elapsed > (st.session_state.time_limit + 1.5):
            st.session_state.auto_timeout = True
            return True
    return False


def render_js_timer():
    """渲染JS倒计时组件"""
    if not st.session_state.quiz_active or st.session_state.show_result:
        return

    # 确保 question_start_time 存在
    if not hasattr(st.session_state, 'question_start_time') or st.session_state.question_start_time is None:
        start_question_timer()  # 如果不存在，重新开始计时
        return

    end_time = st.session_state.question_start_time + st.session_state.time_limit

    js = f"""
    <div id="timer_box" style="
        font-size: 18px; font-weight: bold; 
        background: #e8f5e9; border: 2px solid #4CAF50;
        padding: 8px 16px; border-radius: 8px; text-align: center;
        width: 100%; white-space: nowrap;
        box-shadow: 0 2px 4px rgba(0,0,0,0.1);
    ">
        ⏱️ 加载中...
    </div>
    <script>
    (function() {{
        var endTime = {end_time};
        var timerDiv = document.getElementById("timer_box");

        function updateTimer() {{
            var now = new Date().getTime() / 1000;
            var left = Math.max(0, endTime - now);

            if (left <= 0) {{
                timerDiv.innerHTML = "⚠️ 时间到！";
                timerDiv.style.color = "white";
                timerDiv.style.background = "#f44336";
                timerDiv.style.borderColor = "#d32f2f";
                setTimeout(() => {{
                    var submitBtn = document.querySelector('[data-testid="baseButton-secondary"]');
                    if (submitBtn) submitBtn.click();
                }}, 1000);
                return;
            }}

            var minutes = Math.floor(left / 60);
            var seconds = Math.floor(left % 60);

            if (minutes > 0) {{
                timerDiv.innerHTML = "⏱️ " + minutes + "分" + seconds + "秒";
            }} else {{
                timerDiv.innerHTML = "⏱️ " + seconds + "秒";
            }}

            if (left <= 10) {{
                timerDiv.style.color = "#ff5722";
                timerDiv.style.background = "#fff3e0";
                timerDiv.style.borderColor = "#ff9800";
            }}

            if (left <= 5) {{
                timerDiv.style.color = "#f44336";
                timerDiv.style.background = "#ffebee";
                timerDiv.style.borderColor = "#f44336";
            }}

            requestAnimationFrame(updateTimer);
        }}
        updateTimer();
    }})();
    </script>
    """
    components.html(js, height=60)


# --- 核心流程控制 ---
def start_quiz(mode, continue_progress=False, progress_data=None):
    """通用的开始刷题入口 - 增强错题重练筛选"""
    if st.session_state.data is None and not continue_progress:
        st.error("请先导入题库")
        return

    # 重置状态
    st.session_state.current_index = 0
    st.session_state.show_result = False
    st.session_state.user_answer = None
    st.session_state.question_results = []
    st.session_state.quiz_completed = False
    st.session_state.quiz_active = True
    st.session_state.quiz_start_time = time.time()
    st.session_state.auto_timeout = False
    st.session_state.force_exit_results = False
    st.session_state.show_answer_card = False
    st.session_state.jump_to_question = None  # 重置跳转题目
    st.session_state.show_answer_card_detail = False  # 重置答题卡详情显示
    st.session_state.celebration_shown = False  # 新增：初始化庆祝状态

    # 新增：初始化计时器相关变量
    st.session_state.question_start_time = time.time()
    st.session_state.quiz_end_time = None

    if continue_progress and progress_data:
        # 继续上次进度
        st.session_state.current_index = progress_data.get('current_index', 0)
        # 修复：确保question_results存在且为列表
        question_results_json = progress_data.get('question_results', [])
        if isinstance(question_results_json, str):
            try:
                st.session_state.question_results = json.loads(question_results_json)
            except:
                st.session_state.question_results = []
        else:
            st.session_state.question_results = question_results_json

        # 设置刷题模式
        if progress_data.get('practice_mode') == 'review':
            st.session_state.review_mode = True
            st.session_state.current_file_name = "错题重练"
            st.session_state.current_bank_name = "错题重练"
        elif progress_data.get('practice_mode') == 'random':
            st.session_state.random_mode = True
            st.session_state.review_mode = False
        elif progress_data.get('practice_mode') == 'sequential':
            st.session_state.random_mode = False
            st.session_state.review_mode = False

        # 重置计时器，重新开始当前题目的计时
        st.session_state.question_start_time = time.time()
        st.success(
            f"已加载上次进度: 已完成 {progress_data.get('current_index', 0)}/{progress_data.get('total_questions', 0)} 题")

    elif mode == 'review':
        st.session_state.review_mode = True

        # 获取错题列表
        wrong_list = get_wrong_questions()

        # 应用筛选条件
        filtered_wrong_list = []
        for wrong in wrong_list:
            # 题型筛选
            q_type = wrong.get('题型', '')
            if st.session_state.selected_types and q_type not in st.session_state.selected_types:
                continue

            # 题库筛选
            file_name = wrong.get('_file_name', '')
            if (hasattr(st.session_state, 'wrong_book_filter') and
                    st.session_state.wrong_book_filter and
                    st.session_state.wrong_book_filter != '全部' and
                    file_name != st.session_state.wrong_book_filter):
                continue

            # 添加原文件名信息
            wrong['_original_file_name'] = file_name
            filtered_wrong_list.append(wrong)

        if not filtered_wrong_list:
            st.error("没有符合条件的错题")
            st.session_state.quiz_active = False
            return

        # 转换为DataFrame
        wrong_df = pd.DataFrame(filtered_wrong_list)
        st.session_state.data = wrong_df

        # 标记为错题重练模式
        st.session_state.current_file_name = "错题重练"
        st.session_state.current_bank_name = "错题重练"

        # 随机模式处理
        if st.session_state.wrong_book_random_mode:
            st.session_state.random_mode = True
            indices = list(range(len(wrong_df)))
            if len(indices) > st.session_state.question_count:
                indices = random.sample(indices, st.session_state.question_count)
            random.shuffle(indices)
            st.session_state.random_indices = indices
        else:
            st.session_state.random_mode = False
            st.session_state.random_indices = []

        # 保存原题库信息
        if not st.session_state.original_bank_before_review:
            active_bank = get_active_question_bank()
            if active_bank:
                st.session_state.original_bank_before_review = {
                    'id': active_bank['id'],
                    'name': active_bank['bank_name'],
                    'file': active_bank['file_name']
                }

    elif mode == 'random':
        st.session_state.random_mode = True
        st.session_state.review_mode = False
        df = st.session_state.data

        # 备份原始数据（重要：不修改原始数据）
        if not hasattr(st.session_state, 'original_data_backup'):
            st.session_state.original_data_backup = df.copy()

        indices = generate_random_indices(
            df,
            st.session_state.question_count,
            st.session_state.selected_types
        )
        st.session_state.random_indices = indices

        if not indices:
            st.error("未找到符合条件的题目")
            st.session_state.quiz_active = False
            return

    elif mode == 'sequential':
        st.session_state.random_mode = False
        st.session_state.review_mode = False
        st.session_state.practice_mode = 'sequential'  # 明确设置模式

        df = st.session_state.data

        # 备份原始数据（重要：不修改原始数据）
        if not hasattr(st.session_state, 'original_data_backup'):
            st.session_state.original_data_backup = df.copy()

        # 应用题型筛选
        if not st.session_state.selected_types:
            # 如果未选择题型，使用所有题型
            filtered_df = df
        else:
            filtered_df = df[df['题型'].isin(st.session_state.selected_types)]

        if len(filtered_df) == 0:
            st.error("未找到符合条件的题目")
            st.session_state.quiz_active = False
            return

        # 获取筛选后的索引
        quiz_indices = filtered_df.index.tolist()

        # 获取设置的题目数量 - 关键修复
        target_count = st.session_state.get('question_count', len(quiz_indices))

        # 重要：确保question_count已被正确设置
        if not hasattr(st.session_state, 'question_count'):
            st.session_state.question_count = len(quiz_indices)
        elif st.session_state.question_count > len(quiz_indices):
            st.session_state.question_count = len(quiz_indices)

        # 应用题目数量限制
        if st.session_state.question_count < len(quiz_indices):
            quiz_indices = quiz_indices[:st.session_state.question_count]

        # 保存索引队列
        st.session_state.quiz_queue_indices = quiz_indices
        st.session_state.random_indices = []  # 确保随机索引为空

        # 调试信息
        print(
            f"顺序模式: 筛选后{len(filtered_df)}题, 设置数量{st.session_state.question_count}, 实际使用{len(quiz_indices)}题")

        # 如果继续进度，需要调整索引
        if continue_progress and progress_data:
            # 确保当前索引不超过队列长度
            progress_index = progress_data.get('current_index', 0)
            if progress_index >= len(quiz_indices):
                st.session_state.current_index = len(quiz_indices) - 1
            else:
                st.session_state.current_index = progress_index

    # 收起侧边栏
    st.session_state.sidebar_collapsed = True

    # 开始第一题计时
    start_question_timer()


def submit_answer_action(row):
    """提交答案处理"""
    is_timeout = check_timeout_logic()
    user_ans = st.session_state.user_answer

    if is_timeout:
        user_ans = user_ans if user_ans else "超时未答"
        st.session_state.auto_timeout = True

    if not user_ans and not is_timeout:
        st.warning("请选择或填写答案")
        return

    st.session_state.show_result = True

    # 判分逻辑
    correct_ans = str(row['答案']).strip()
    is_correct = False

    if is_timeout:
        is_correct = False
    else:
        if row.get('题型') == '多选题':
            is_correct = (''.join(sorted(str(user_ans))) == ''.join(sorted(correct_ans)))
        else:
            is_correct = (str(user_ans).upper() == correct_ans.upper())

    # 记录结果 - 时间保留一位小数
    time_spent = time.time() - st.session_state.question_start_time
    st.session_state.question_results.append({
        'index': st.session_state.current_index,
        'question': row['题目'],
        'user': user_ans,
        'correct': correct_ans,
        'is_correct': is_correct,
        'time': round(min(time_spent, st.session_state.time_limit), 1)
    })

    # 错题入库 - 添加文件名
    if not is_correct:
        add_to_wrong_book(row, st.session_state.current_file_name)

    # 自动保存进度
    if st.session_state.current_bank_id and st.session_state.practice_mode:
        # 计算总题目数
        if st.session_state.random_mode:
            total_q = len(st.session_state.random_indices)
        elif hasattr(st.session_state, 'quiz_queue_indices') and st.session_state.quiz_queue_indices:
            total_q = len(st.session_state.quiz_queue_indices)
        else:
            total_q = len(st.session_state.data)

        save_study_progress(
            bank_id=st.session_state.current_bank_id,
            practice_mode=st.session_state.practice_mode,
            current_index=st.session_state.current_index,
            question_results=st.session_state.question_results,
            total_questions=total_q
        )


def restore_original_data():
    """恢复原始题库数据"""
    if hasattr(st.session_state, 'original_data_backup'):
        st.session_state.data = st.session_state.original_data_backup
        # 清除备份
        del st.session_state.original_data_backup

    if hasattr(st.session_state, 'quiz_queue_indices'):
        del st.session_state.quiz_queue_indices


# --- UI 组件函数 ---
def render_preview_table(df, truncate_chars=3, show_all=True):
    """渲染数据预览 - 修改为截断3个中文字符，显示前五行"""
    st.markdown("""
        <style>
        .preview-table td { 
            max-width: 120px; 
            overflow: hidden; 
            text-overflow: ellipsis; 
            white-space: nowrap; 
        }
        .preview-table th { 
            max-width: 120px; 
            overflow: hidden; 
            text-overflow: ellipsis; 
            white-space: nowrap; 
        }
        </style>
    """, unsafe_allow_html=True)

    # 复制数据并处理NaN值
    display_df = df.copy()
    display_df = display_df.fillna('')

    if show_all:
        display_df = display_df.head(5)

        for col in display_df.columns:
            display_df[col] = display_df[col].astype(str).apply(
                lambda x: x[:truncate_chars] + '..' if len(x) > truncate_chars else x
            )
        st.dataframe(display_df, use_container_width=True)
        st.caption(f"预览前5行（每单元格最多显示{truncate_chars}个字符），共{len(df)}行数据")
    else:
        if '题型' in display_df.columns:
            question_types = display_df['题型'].unique()
            preview_samples = []
            for q_type in question_types:
                type_samples = display_df[display_df['题型'] == q_type]
                if len(type_samples) > 0:
                    sample = type_samples.sample(1).iloc[0]
                    preview_samples.append(sample)

            if preview_samples:
                preview_df = pd.DataFrame(preview_samples)

                for col in preview_df.columns:
                    preview_df[col] = preview_df[col].astype(str).apply(
                        lambda x: x[:truncate_chars] + '..' if len(x) > truncate_chars else x
                    )

                st.dataframe(preview_df, use_container_width=True)
                st.caption(f"每种题型预览1题（共{len(preview_df)}题），共{len(df)}行数据")
            else:
                st.info("暂无数据可预览")
        else:
            for col in display_df.columns:
                display_df[col] = display_df[col].astype(str).apply(
                    lambda x: x[:truncate_chars] + '..' if len(x) > truncate_chars else x
                )
            st.dataframe(display_df.head(5), use_container_width=True)
            st.caption(f"预览前5行（每单元格最多显示{truncate_chars}个字符），共{len(df)}行数据")


# --- 新增：统一题目渲染函数 ---
def render_unified_question(row, show_result=False, user_answer=None, correct_answer=None,
                            is_correct=None, is_detail_view=False, question_index=None):
    """
    统一渲染题目，用于答题界面和详情查看界面

    参数:
        row: 题目数据行
        show_result: 是否显示答案结果
        user_answer: 用户答案
        correct_answer: 正确答案
        is_correct: 是否正确
        is_detail_view: 是否为详情查看模式
        question_index: 题目索引（用于键盘控制）
    """
    with st.container():
        st.markdown('<div class="question-card">', unsafe_allow_html=True)

        # 题目信息头
        col_info1, col_info2 = st.columns([6, 2])
        with col_info1:
            # 统一题号显示逻辑（解决第7个问题）
            if question_index is not None:
                # 优先显示原始题号，如果没有则显示索引号
                if '题号' in row and str(row['题号']).strip():
                    original_number = row['题号']
                    # 确保不是重复的编号
                    if isinstance(original_number, (int, float)):
                        display_number = f"Q{int(original_number)}"
                    else:
                        # 处理字符串题号
                        display_number = f"Q{original_number}" if not str(original_number).startswith('Q') else str(original_number)
                    st.markdown(f"### {display_number}")
                else:
                    st.markdown(f"### Q{question_index + 1}")
            else:
                # 如果没有question_index，显示原始题号
                if '题号' in row and str(row['题号']).strip():
                    original_number = row['题号']
                    if isinstance(original_number, (int, float)):
                        display_number = f"Q{int(original_number)}"
                    else:
                        display_number = f"Q{original_number}" if not str(original_number).startswith('Q') else str(original_number)
                    st.markdown(f"### {display_number}")
                else:
                    st.markdown(f"### ")
            st.markdown(f"**{row['题目']}**")

        with col_info2:
            if not is_detail_view:
                st.metric("题型", row['题型'])
            else:
                st.caption(f"题型: {row['题型']}")

        st.divider()

        q_type = row.get('题型', '单选题')

        # 渲染选项（根据题型）
        if q_type in ['单选题', '判断题']:
            opts = []
            option_values = []

            if q_type == '判断题':
                opts = ['A. 正确', 'B. 错误']
                option_values = ['A', 'B']
            else:
                for i in range(st.session_state.option_columns_count):
                    val = row.get(f'选项{chr(65 + i)}', '').strip()
                    if val:
                        opts.append(f"{chr(65 + i)}. {val}")
                        option_values.append(chr(65 + i))

            if show_result and is_detail_view:
                # 详情查看模式显示所有选项
                for opt in opts:
                    st.write(opt)
            elif not is_detail_view:
                # 正常答题模式使用radio
                val = st.radio(
                    "请选择答案:",
                    opts,
                    key=f"detail_radio_{question_index}" if is_detail_view else f"q_{question_index}",
                    disabled=show_result or is_detail_view,
                    index=None
                )

        elif q_type == '多选题':
            st.write("**多选题 (可多选):**")
            options = []
            for i in range(st.session_state.option_columns_count):
                val = row.get(f'选项{chr(65 + i)}', '').strip()
                if val:
                    options.append((chr(65 + i), val))

            if show_result and is_detail_view:
                for opt_key, opt_val in options:
                    st.write(f"{opt_key}. {opt_val}")
            elif not is_detail_view:
                choices = []
                for opt_key, opt_val in options:
                    if st.checkbox(
                            f"{opt_key}. {opt_val}",
                            key=f"detail_check_{opt_key}_{question_index}" if is_detail_view else f"mq_{opt_key}_{question_index}",
                            disabled=show_result or is_detail_view
                    ):
                        choices.append(opt_key)

        elif q_type == '填空题':
            if is_detail_view:
                st.write("**填空题**")
            elif not is_detail_view:
                user_input = st.text_input(
                    "请输入答案:",
                    key=f"detail_text_{question_index}" if is_detail_view else f"t_{question_index}",
                    disabled=show_result or is_detail_view,
                    placeholder="在此输入答案"
                )

        # 显示答案结果（如果需要）
        if show_result and user_answer is not None and correct_answer is not None:
            st.divider()

            if is_correct:
                st.success("🎉 **回答正确！**")
            else:
                st.error("❌ **回答错误**")

            st.markdown(f"**你的答案:** {user_answer}")
            st.markdown(f"**正确答案:** {correct_answer}")

            # 显示解析
            explanation = row.get('解析', '').strip()
            if explanation:
                with st.expander("📝 查看解析", expanded=True):
                    st.info(explanation)

        st.markdown("</div>", unsafe_allow_html=True)


def render_wrong_book_page():
    """渲染错题本页面 - 简化筛选布局"""
    wrong_files = get_wrong_book_files()

    st.header("📕 错题本")

    # 简化筛选布局 - 恢复到原来的三列
    col_sort, col_filter, col_stats = st.columns([1, 2, 1])

    with col_sort:
        # 排序选项映射 - 只保留错误次数和最近错误两个选项
        sort_options_mapping = {
            "错误次数": "error_count",
            "最近错误": "recent",
            # 移除以下3个选项，但保留其功能供内部使用
            # "完全随机": "random",
            # "错误次数随机": "error_count_random",
            # "最近错误随机": "recent_random"
        }

        # 反向映射，用于显示
        sort_display_mapping = {v: k for k, v in sort_options_mapping.items()}

        # 获取当前排序方式
        current_sort = st.session_state.get('wrong_book_sort', 'error_count')
        # 如果当前排序方式是已移除的选项，则默认设为错误次数
        if current_sort not in sort_display_mapping:
            current_sort = 'error_count'
        current_display = sort_display_mapping.get(current_sort, "错误次数")

        # 构建显示选项 - 只显示两个选项
        display_options = list(sort_options_mapping.keys())

        # 找到当前显示选项的索引
        default_index = 0
        for idx, option in enumerate(display_options):
            if sort_options_mapping[option] == current_sort:
                default_index = idx
                break

        sort_option = st.selectbox(
            "排序方式",
            display_options,
            index=default_index,
            key="wrong_book_sort_select"
        )

        # 更新排序方式
        selected_sort = sort_options_mapping[sort_option]
        if selected_sort != st.session_state.wrong_book_sort:
            st.session_state.wrong_book_sort = selected_sort
            st.session_state.wrong_book_sort_display = sort_option

    with col_filter:
        if wrong_files:
            filter_options = ['全部'] + wrong_files

            default_index = 0
            if st.session_state.wrong_book_filter:
                for idx, option in enumerate(filter_options):
                    if option == st.session_state.wrong_book_filter:
                        default_index = idx
                        break

            selected_filter = st.selectbox(
                "按题库筛选",
                filter_options,
                index=default_index,
                key="wrong_book_filter_select"
            )

            if selected_filter == '全部':
                current_filter = None
            else:
                current_filter = selected_filter
            st.session_state.wrong_book_filter = current_filter
        else:
            current_filter = None
            st.session_state.wrong_book_filter = None
            st.selectbox("按题库筛选", ["全部"], index=0, key="wrong_book_filter_select", disabled=True)

    with col_stats:
        filter_to_use = st.session_state.wrong_book_filter if hasattr(st.session_state,
                                                                      'wrong_book_filter') else current_filter

        if filter_to_use:
            wrong_list = get_wrong_questions(file_filter=filter_to_use, sort_by=st.session_state.wrong_book_sort)
        else:
            wrong_list = get_wrong_questions(sort_by=st.session_state.wrong_book_sort)

        st.metric("当前错题", f"{len(wrong_list)} 道")
        if filter_to_use:
            st.caption(f"来自: {filter_to_use}")

    # 操作按钮行
    col_refresh, col_clear, col_empty = st.columns([1, 1, 2])

    with col_refresh:
        if st.button("🔄 刷新错题本", key="refresh_wrong_book"):
            st.rerun()

    with col_clear:
        # 清空当前筛选错题按钮
        if len(wrong_list) > 0:
            if st.button("🗑️ 清空当前筛选错题", key="clear_filtered_wrong", type="secondary"):
                # 显示确认对话框
                with st.container():
                    st.warning("⚠️ 确认清空当前筛选条件下的错题吗？")
                    col_confirm, col_cancel = st.columns(2)
                    with col_confirm:
                        if st.button("确认清空", key="confirm_clear", type="primary"):
                            deleted_count = clear_wrong_book_by_filter(
                                file_filter=filter_to_use,
                                question_types=st.session_state.selected_types if hasattr(st.session_state,
                                                                                          'selected_types') else None
                            )
                            if deleted_count > 0:
                                st.success(f"已清空 {deleted_count} 道错题")
                                time.sleep(1)
                                st.rerun()
                            else:
                                st.info("没有需要清空的错题")
                    with col_cancel:
                        if st.button("取消", key="cancel_clear"):
                            st.rerun()
        else:
            st.button("🗑️ 清空当前筛选错题", key="clear_filtered_wrong_disabled", type="secondary", disabled=True)

    with col_empty:
        st.empty()  # 占位

    if len(wrong_list) > 0:
        types_count = {}
        total_error_count = 0
        for q in wrong_list:
            q_type = q.get('题型', '未知')
            types_count[q_type] = types_count.get(q_type, 0) + 1
            total_error_count += q.get('_error_count', 1)

        st.subheader("📊 错题统计")
        col_stat1, col_stat2, col_stat3 = st.columns(3)

        with col_stat1:
            st.metric("错题数量", f"{len(wrong_list)} 道")
        with col_stat2:
            st.metric("总错误次数", f"{total_error_count} 次")
        with col_stat3:
            avg_errors = total_error_count / len(wrong_list) if len(wrong_list) > 0 else 0
            st.metric("平均错误次数", f"{avg_errors:.1f} 次/题")

        st.subheader("📈 题型分布")
        if types_count:
            type_cols = st.columns(len(types_count))
            for idx, (q_type, count) in enumerate(types_count.items()):
                with type_cols[idx]:
                    st.metric(q_type, count)
        else:
            st.info("暂无题型分布数据")

        st.subheader("🚀 操作")
        action_col1, action_col2, action_col3, action_col4 = st.columns(4)

        with action_col1:
            if st.button("顺序重练", type="primary", use_container_width=True,
                         key="start_review_sequential"):
                # 顺序重练模式 - 按最近错误时间排序
                start_review_sequential()

        with action_col2:
            if st.button("随机重练", type="primary", use_container_width=True,
                         key="start_review_random"):
                # 随机重练模式 - 完全随机排序
                start_review_random()

        with action_col3:
            if st.button("按错误次数刷题", type="primary", use_container_width=True,
                         key="start_review_error_count"):
                # 按错误次数排序刷题 - 错误次数高的先刷，相同次数随机
                start_error_count_review()

        with action_col4:
            if len(wrong_list) > 0:
                export_df = pd.DataFrame(wrong_list)
                internal_fields = ['_db_id', '_file_name', '_added_time', '_error_count',
                                   '_first_wrong_time', '_last_wrong_time']
                for field in internal_fields:
                    if field in export_df.columns:
                        export_df = export_df.drop(columns=[field])

                st.download_button(
                    "📥 导出CSV",
                    export_df.to_csv(index=False).encode('utf-8-sig'),
                    f"错题本_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                    "text/csv",
                    use_container_width=True
                )
            else:
                st.button("📥 导出CSV", disabled=True, use_container_width=True)

        st.subheader("📝 错题列表")
        # 使用存储的显示值
        sort_display = st.session_state.get('wrong_book_sort_display', '错误次数')
        st.caption(f"排序方式: {sort_display}")

        page_size = st.session_state.wrong_book_page_size
        total_pages = max(1, (len(wrong_list) + page_size - 1) // page_size)

        page_col1, page_col2 = st.columns([1, 3])
        with page_col1:
            page = st.number_input("页码", 1, total_pages, 1, key="wrong_page_input")
        with page_col2:
            st.caption(f"共{total_pages}页，{len(wrong_list)}道错题")

        start_idx = (page - 1) * page_size
        end_idx = start_idx + page_size

        current_page_questions = wrong_list[start_idx:end_idx]

        for idx, q in enumerate(current_page_questions, start=start_idx + 1):
            with st.container():
                file_info = ""
                if '_file_name' in q and q['_file_name']:
                    file_info = f" | 来源: {q['_file_name']}"

                error_info = ""
                error_count = q.get('_error_count', 1)
                if error_count > 1:
                    error_badge = f"<span class='error-count-badge'>{error_count}次</span>"
                    st.markdown(f"**{idx}. {q['题目'][:80]}...** {error_badge}", unsafe_allow_html=True)
                else:
                    st.markdown(f"**{idx}. {q['题目'][:80]}...**")

                col_info, col_action = st.columns([4, 1])
                with col_info:
                    st.caption(f"题型: {q.get('题型', '未知')}{file_info}")
                    if '_first_wrong_time' in q and '_last_wrong_time' in q:
                        st.caption(f"首次错误: {q['_first_wrong_time']} | 最近错误: {q['_last_wrong_time']}")
                with col_action:
                    if st.button("删除", key=f"del_{q['_db_id']}"):
                        if delete_wrong_question(q['_db_id']):
                            st.success("删除成功")
                            time.sleep(0.5)
                            st.rerun()
                st.divider()
    else:
        st.info("暂无错题记录")
        st.markdown("""
        ### 💡 提示
        - 在刷题过程中答错的题目会自动添加到错题本
        - 同一题目多次答错会增加错误次数，不会重复记录
        - 错题本中的题目可以专门进行重练
        - 答对后可以从错题本中移除
        - 错题按来源文件进行分类管理
        """)


def start_review_sequential():
    """顺序重练错题（按最近错误时间排序）"""
    # 获取当前筛选条件下的错题
    filter_to_use = st.session_state.get('wrong_book_filter', None)

    # 使用最近错误时间排序（按最近错误时间降序，相同时间随机排序）
    wrong_list = get_wrong_questions(
        file_filter=filter_to_use,
        sort_by='recent_random'  # 使用新的排序方式
    )

    if not wrong_list:
        st.warning("没有符合条件的错题")
        return

    # 转换为DataFrame
    wrong_df = pd.DataFrame(wrong_list)

    # 保存到session state
    st.session_state.data = wrong_df
    st.session_state.current_file_name = "错题重练"
    st.session_state.current_bank_name = "错题重练"
    st.session_state.review_mode = True
    st.session_state.wrong_book_random_mode = False

    # 设置题型（默认选中所有题型）
    if '题型' in wrong_df.columns:
        all_types = wrong_df['题型'].unique()
        st.session_state.selected_types = list(all_types)

    # 保存原题库信息
    if not st.session_state.original_bank_before_review:
        active_bank = get_active_question_bank()
        if active_bank:
            st.session_state.original_bank_before_review = {
                'id': active_bank['id'],
                'name': active_bank['bank_name'],
                'file': active_bank['file_name']
            }

    # 开始刷题
    start_quiz('review')
    st.rerun()

def start_review_random():
    """随机重练错题（完全随机排序）"""
    # 获取当前筛选条件下的错题
    filter_to_use = st.session_state.get('wrong_book_filter', None)

    # 使用完全随机排序
    wrong_list = get_wrong_questions(
        file_filter=filter_to_use,
        sort_by='random'  # 完全随机排序
    )

    if not wrong_list:
        st.warning("没有符合条件的错题")
        return

    # 转换为DataFrame
    wrong_df = pd.DataFrame(wrong_list)

    # 保存到session state
    st.session_state.data = wrong_df
    st.session_state.current_file_name = "错题重练"
    st.session_state.current_bank_name = "错题重练"
    st.session_state.review_mode = True
    st.session_state.wrong_book_random_mode = True  # 启用随机模式

    # 设置题型（默认选中所有题型）
    if '题型' in wrong_df.columns:
        all_types = wrong_df['题型'].unique()
        st.session_state.selected_types = list(all_types)

    # 设置题目数量
    max_questions = min(20, len(wrong_df))
    if max_questions > 1:
        st.session_state.question_count = min(10, max_questions)
    else:
        st.session_state.question_count = 1

    # 保存原题库信息
    if not st.session_state.original_bank_before_review:
        active_bank = get_active_question_bank()
        if active_bank:
            st.session_state.original_bank_before_review = {
                'id': active_bank['id'],
                'name': active_bank['bank_name'],
                'file': active_bank['file_name']
            }

    # 开始刷题
    start_quiz('review')
    st.rerun()

def start_error_count_review():
    """按错误次数排序刷题（错误次数高的先刷，相同错误次数的随机排序）"""
    # 获取当前筛选条件下的错题
    filter_to_use = st.session_state.get('wrong_book_filter', None)

    # 使用错误次数随机排序（按错误次数降序，相同错误次数随机排序）
    wrong_list = get_wrong_questions(
        file_filter=filter_to_use,
        sort_by='error_count_random'  # 使用错误次数随机排序
    )

    if not wrong_list:
        st.warning("没有符合条件的错题")
        return

    # 转换为DataFrame
    wrong_df = pd.DataFrame(wrong_list)

    # 保存到session state
    st.session_state.data = wrong_df
    st.session_state.current_file_name = "错题重练"
    st.session_state.current_bank_name = "错题重练"
    st.session_state.review_mode = True
    st.session_state.wrong_book_random_mode = False  # 使用顺序模式，但按特定顺序

    # 设置题型（默认选中所有题型）
    if '题型' in wrong_df.columns:
        all_types = wrong_df['题型'].unique()
        st.session_state.selected_types = list(all_types)

    # 保存原题库信息
    if not st.session_state.original_bank_before_review:
        active_bank = get_active_question_bank()
        if active_bank:
            st.session_state.original_bank_before_review = {
                'id': active_bank['id'],
                'name': active_bank['bank_name'],
                'file': active_bank['file_name']
            }

    # 开始刷题
    start_quiz('review')
    st.rerun()


def start_review_random():
    """随机重练错题（完全随机排序）"""
    # 获取当前筛选条件下的错题
    filter_to_use = st.session_state.get('wrong_book_filter', None)

    # 使用完全随机排序
    wrong_list = get_wrong_questions(
        file_filter=filter_to_use,
        sort_by='random'  # 完全随机排序
    )

    if not wrong_list:
        st.warning("没有符合条件的错题")
        return

    # 转换为DataFrame
    wrong_df = pd.DataFrame(wrong_list)

    # 保存到session state
    st.session_state.data = wrong_df
    st.session_state.current_file_name = "错题重练"
    st.session_state.current_bank_name = "错题重练"
    st.session_state.review_mode = True
    st.session_state.wrong_book_random_mode = True  # 启用随机模式

    # 设置题型（默认选中所有题型）
    if '题型' in wrong_df.columns:
        all_types = wrong_df['题型'].unique()
        st.session_state.selected_types = list(all_types)

    # 设置题目数量
    max_questions = min(20, len(wrong_df))
    if max_questions > 1:
        st.session_state.question_count = min(10, max_questions)
    else:
        st.session_state.question_count = 1

    # 保存原题库信息
    if not st.session_state.original_bank_before_review:
        active_bank = get_active_question_bank()
        if active_bank:
            st.session_state.original_bank_before_review = {
                'id': active_bank['id'],
                'name': active_bank['bank_name'],
                'file': active_bank['file_name']
            }

    # 开始刷题
    start_quiz('review')
    st.rerun()


def start_error_count_review():
    """按错误次数排序刷题（错误次数高的先刷，相同错误次数的随机排序）"""
    # 获取当前筛选条件下的错题
    filter_to_use = st.session_state.get('wrong_book_filter', None)

    # 使用错误次数随机排序（按错误次数降序，相同错误次数随机排序）
    wrong_list = get_wrong_questions(
        file_filter=filter_to_use,
        sort_by='error_count_random'  # 使用错误次数随机排序
    )

    if not wrong_list:
        st.warning("没有符合条件的错题")
        return

    # 转换为DataFrame
    wrong_df = pd.DataFrame(wrong_list)

    # 保存到session state
    st.session_state.data = wrong_df
    st.session_state.current_file_name = "错题重练"
    st.session_state.current_bank_name = "错题重练"
    st.session_state.review_mode = True
    st.session_state.wrong_book_random_mode = False  # 使用顺序模式，但按特定顺序

    # 设置题型（默认选中所有题型）
    if '题型' in wrong_df.columns:
        all_types = wrong_df['题型'].unique()
        st.session_state.selected_types = list(all_types)

    # 保存原题库信息
    if not st.session_state.original_bank_before_review:
        active_bank = get_active_question_bank()
        if active_bank:
            st.session_state.original_bank_before_review = {
                'id': active_bank['id'],
                'name': active_bank['bank_name'],
                'file': active_bank['file_name']
            }

    # 开始刷题
    start_quiz('review')
    st.rerun()


def render_stats_page():
    """渲染学习统计页面"""
    st.header("📈 学习统计")

    daily_df = get_daily_summary()

    if not daily_df.empty:
        # 过滤掉没有数据的日期
        daily_df = daily_df[daily_df['total_questions'] > 0]

        total_questions = daily_df['total_questions'].sum()
        total_correct = daily_df['correct_answers'].sum()
        avg_accuracy = daily_df['accuracy'].mean() if total_questions > 0 else 0
        total_time = daily_df['total_time'].sum()

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("总题数", total_questions)
        col2.metric("总正确数", total_correct)
        col3.metric("平均正确率", f"{avg_accuracy:.1f}%")
        col4.metric("总学习时间", f"{total_time // 60}分{total_time % 60}秒")

        st.subheader("📅 每日学习记录")
        display_df = daily_df.copy()

        if 'date' in display_df.columns:
            display_df['date'] = pd.to_datetime(display_df['date']).dt.strftime('%Y-%m-%d')

        display_df['accuracy'] = display_df['accuracy'].round(1)
        display_df = display_df.rename(columns={
            'date': '日期',
            'total_questions': '总题数',
            'correct_answers': '正确数',
            'accuracy': '正确率%',
            'total_time': '用时(秒)'
        })

        display_df = display_df.sort_values('日期', ascending=False)
        st.dataframe(display_df, use_container_width=True)

        if len(daily_df) > 1:
            st.subheader("📊 正确率趋势（按日期）")

            chart_data = daily_df[['date', 'accuracy']].copy()
            chart_data['date'] = pd.to_datetime(chart_data['date'])
            chart_data = chart_data.sort_values('date')
            chart_data = chart_data.set_index('date')

            # 配置图表，禁用缩放
            st.line_chart(chart_data, use_container_width=True)

            if 'total_questions' in daily_df.columns:
                st.subheader("🔥 学习强度热力图")

                intensity_data = daily_df[['date', 'total_questions']].copy()
                intensity_data['date'] = pd.to_datetime(intensity_data['date'])
                intensity_data = intensity_data.sort_values('date')
                intensity_data = intensity_data.set_index('date')

                # 使用条形图，设置合适的宽度
                st.bar_chart(intensity_data, use_container_width=True)
    else:
        st.info("暂无学习历史数据")
        st.markdown("""
        ### 📊 统计说明
        - 系统会自动记录每次刷题的数据并按日汇总
        - 可以查看正确率趋势和学习强度
        - 数据保存30天
        - 横坐标为学习日期，按时间顺序排列
        """)


def render_import_page():
    """渲染导入题库页面"""
    st.header("📂 导入题库")

    if st.session_state.import_step == 'upload':
        render_upload_step()
    elif st.session_state.import_step == 'mapping':
        render_mapping_step()
    elif st.session_state.import_step == 'confirm':
        render_confirm_step()


def render_upload_step():
    """渲染上传步骤"""
    st.markdown("""
    ### 步骤 1: 上传文件
    - 支持 Excel (.xlsx, .xls) 和 CSV 格式
    - 文件应包含题目、答案等必要信息
    - 建议文件大小不超过 10MB
    - 下载下方模板了解标准格式
    """)

    template_df = create_template_download()

    with st.expander("📋 下载标准模板", expanded=False):
        st.markdown("**综合题库模板（包含题号和题型列）**")
        st.markdown(download_template(template_df, "综合题库模板"), unsafe_allow_html=True)

        st.markdown("**模板预览:**")
        preview_df = template_df.copy()

        preview_cols = ['题号', '题型', '题目', '答案']
        if '解析' in preview_df.columns:
            preview_cols.append('解析')

        st.dataframe(preview_df[preview_cols].head(3), use_container_width=True)
        st.caption("模板包含题号、题型列，以及单选题、多选题、判断题、填空题各1道示例题")

    uploaded_file = st.file_uploader(
        "选择文件",
        type=['xlsx', 'xls', 'csv'],
        help="请上传题库文件",
        key="file_uploader"
    )

    if uploaded_file:
        try:
            # 修复问题3：新文件上传时重置选项列数
            if uploaded_file.name != st.session_state.current_file_name:
                st.session_state.current_file_name = uploaded_file.name
                st.session_state.current_bank_name = None
                st.session_state.current_bank_file = None
                # 修复问题3：重置选项列数为默认值4
                st.session_state.option_columns_count = 4
                st.session_state.file_uploaded = True
                file_size = uploaded_file.size / 1024

                if file_size > 10240:
                    st.warning(f"文件较大 ({file_size / 1024:.1f}MB)，处理可能需要时间")

                with st.spinner("读取文件中..."):
                    if uploaded_file.name.endswith('.csv'):
                        try:
                            df = pd.read_csv(uploaded_file, encoding='utf-8')
                        except UnicodeDecodeError:
                            try:
                                df = pd.read_csv(uploaded_file, encoding='gbk')
                            except UnicodeDecodeError:
                                df = pd.read_csv(uploaded_file, encoding='latin1')
                    else:
                        df = pd.read_excel(uploaded_file)

                if df is not None and not df.empty:
                    st.session_state.original_data = df
                    st.session_state.column_mapping = auto_match_columns(df.columns.tolist())

                    st.success(f"✅ 成功读取文件: {uploaded_file.name}")

                    col1, col2, col3 = st.columns(3)
                    col1.metric("总行数", len(df))
                    col2.metric("总列数", len(df.columns))
                    col3.metric("文件大小", f"{file_size:.1f}KB")

                    st.subheader("📊 数据预览（前5行，截断显示）")
                    render_preview_table(df, truncate_chars=3, show_all=True)
                else:
                    st.error("读取的文件为空")
                    return
            else:
                df = st.session_state.original_data
                if df is not None:
                    st.info(f"已加载文件: {uploaded_file.name}")

            if st.button("下一步：配置列映射", type="primary", key="next_to_mapping"):
                if st.session_state.original_data is not None:
                    st.session_state.import_step = 'mapping'
                    st.rerun()
                else:
                    st.error("请先上传文件")

        except Exception as e:
            st.error(f"读取失败: {str(e)}")
    else:
        st.info("### 📄 数据格式示例")
        st.markdown("""
        **标准格式CSV文件结构：**
        ```
        题号,题型,题目,答案,选项A,选项B,选项C,选项D,选项E,选项F,解析
        1,单选题,Python是一种什么样的语言？,A,一种高级编程语言,一种数据库系统,一种操作系统,一种硬件设备,,,解析内容
        2,多选题,下列哪些是Python的特点？,ABC,简单易学,开源免费,跨平台,编译型语言,,,解析内容
        ```
        """)

        st.markdown("**对应的数据表格示例：**")
        example_data = pd.DataFrame({
            '题号': [1, 2],
            '题型': ['单选题', '多选题'],
            '题目': ['示例题目1：Python是什么语言？', '示例题目2：Python的特点包括？'],
            '答案': ['A', 'AB'],
            '选项A': ['高级编程语言', '简单易学'],
            '选项B': ['数据库系统', '开源免费'],
            '选项C': ['操作系统', '跨平台'],
            '选项D': ['硬件设备', '编译型语言'],
            '选项E': ['', ''],
            '选项F': ['', ''],
            '解析': ['Python是一种高级编程语言', 'Python是解释型语言，不是编译型']
        })
        st.dataframe(example_data.fillna(''), use_container_width=True)

        st.caption("💡 提示：模板包含题号、题型列，6个选项列（A-F），填空题和判断题等题型可以只填写必要的选项列")


def render_mapping_step():
    """渲染映射配置步骤 - 优化测试结果显示和表格宽度"""
    if st.session_state.original_data is None:
        st.error("请先上传文件")
        st.session_state.import_step = 'upload'
        st.rerun()
        return

    df_raw = st.session_state.original_data
    cols = df_raw.columns.tolist()

    st.markdown("""
    ### 步骤 2: 配置列映射
    请将系统列名映射到您的数据列名
    """)

    # 使用全宽显示原始数据预览
    with st.expander("📊 原始数据预览（前5行，截断显示）", expanded=True):
        render_preview_table(df_raw, truncate_chars=3, show_all=True)

    st.subheader("🔧 映射配置")

    if not st.session_state.column_mapping:
        st.session_state.column_mapping = auto_match_columns(cols)

    mapping = st.session_state.column_mapping

    # 分析答案列，动态确定所需选项数量
    max_option_needed = 0
    answer_column = mapping.get('答案', '')

    if answer_column and answer_column in df_raw.columns:
        for answer in df_raw[answer_column].dropna().astype(str):
            letters = re.findall(r'[A-F]', answer.upper())
            if letters:
                max_letter = max(letters)
                option_index = ord(max_letter) - ord('A') + 1
                if option_index > max_option_needed:
                    max_option_needed = option_index

    # 确保选项列数不会低于检测到的需求，但也不要固定为5
    # 根据检测到的需求自动调整，但最小为2，最大为6
    required_options = max(2, max_option_needed)
    if required_options != st.session_state.option_columns_count:
        st.session_state.option_columns_count = required_options

    # 基本字段映射 - 改为5列，添加题号列
    col1, col2, col3, col4, col5 = st.columns(5)

    with col1:
        current_number = mapping.get('题号', '[不映射]')
        number_options = ['[不映射]'] + cols
        number_index = 0
        if current_number in cols:
            number_index = cols.index(current_number) + 1
        elif current_number == '[不映射]':
            number_index = 0
        mapping['题号'] = st.selectbox(
            "题号列",
            number_options,
            index=number_index,
            help="选择题号列（可选）"
        )

    with col2:
        current_type = mapping.get('题型', '[不映射]')
        type_options = ['[不映射]'] + cols
        type_index = 0
        if current_type in cols:
            type_index = cols.index(current_type) + 1
        elif current_type == '[不映射]':
            type_index = 0
        mapping['题型'] = st.selectbox(
            "题型列",
            type_options,
            index=type_index,
            help="选择题型列（可选，系统会自动识别）"
        )

    with col3:
        current_title = mapping.get('题目', '')
        title_index = 0
        if current_title in cols:
            title_index = cols.index(current_title)
        mapping['题目'] = st.selectbox(
            "题目列 *",
            cols,
            index=title_index,
            help="选择包含题目内容的列"
        )

    with col4:
        current_answer = mapping.get('答案', '')
        answer_index = 0
        if current_answer in cols:
            answer_index = cols.index(current_answer)
        mapping['答案'] = st.selectbox(
            "答案列 *",
            cols,
            index=answer_index,
            help="选择包含答案的列"
        )

    with col5:
        current_explanation = mapping.get('解析', '[不映射]')
        explanation_options = ['[不映射]'] + cols
        explanation_index = 0
        if current_explanation in cols:
            explanation_index = cols.index(current_explanation) + 1
        elif current_explanation == '[不映射]':
            explanation_index = 0
        mapping['解析'] = st.selectbox(
            "解析列",
            explanation_options,
            index=explanation_index,
            help="选择包含解析的列（可选）"
        )

    # 优化高级选项布局，使用亮色方案配色
    with st.expander("⚙️ 高级选项", expanded=True):
        # 使用紧凑布局，减少空白
        st.markdown("**📊 选项列数量设置**")

        # 紧凑布局：一行显示所有元素
        col_count1, col_count2, col_count3, col_count4 = st.columns([1, 1, 1, 3])

        with col_count1:
            st.markdown("<div style='margin-top: 15px; text-align: right;'>选项列数:</div>", unsafe_allow_html=True)

        with col_count2:
            # 紧凑显示当前选项列数
            st.markdown(f"""
            <div style='
                margin-top: 8px;
                text-align: center;
                font-size: 20px;
                font-weight: bold;
                color: #4CAF50;
                padding: 6px;
                background: #e8f5e9;
                border-radius: 6px;
                border: 2px solid #4CAF50;
            '>
                {st.session_state.option_columns_count}
            </div>
            """, unsafe_allow_html=True)

        with col_count3:
            # 紧凑的加减按钮
            button_col1, button_col2 = st.columns(2)
            with button_col1:
                if st.button("➖", key="decrease_option_count", use_container_width=True):
                    if st.session_state.option_columns_count > 2:
                        st.session_state.option_columns_count -= 1
                        st.rerun()
            with button_col2:
                if st.button("➕", key="increase_option_count", use_container_width=True):
                    if st.session_state.option_columns_count < 6:
                        st.session_state.option_columns_count += 1
                        st.rerun()

        with col_count4:
            # 紧凑显示映射信息和提醒 - 使用亮色模式颜色
            st.markdown(f"""
            <div style='
                margin-top: 8px;
                padding: 8px;
                background: #f8f9fa;
                border-radius: 6px;
                border-left: 4px solid #4CAF50;
                color: #333333;
            '>
                <strong>将映射以下选项列：</strong><br>
                {', '.join([f'选项{chr(65 + i)}' for i in range(st.session_state.option_columns_count)])}
            </div>
            """, unsafe_allow_html=True)

            # 重要提醒使用亮色模式颜色
            if max_option_needed > 0:
                required_options = [f'选项{chr(65 + i)}' for i in range(max_option_needed)]
                st.markdown(f"""
                <div style='
                    margin-top: 8px;
                    padding: 8px;
                    background: #fff3cd;
                    border-radius: 6px;
                    border-left: 4px solid #ffc107;
                    color: #856404;
                '>
                    <strong>⚠️ 重要提醒：</strong><br>
                    根据答案分析，您的题库使用了选项到{chr(65 + max_option_needed - 1)}，<br>
                    请确保至少映射以下选项列：<br>
                    {', '.join(required_options)}
                </div>
                """, unsafe_allow_html=True)

        st.session_state.shuffle_mode = st.checkbox(
            "随机打乱选项顺序",
            value=False,
            help="每次显示题目时随机打乱选项顺序"
        )

        st.markdown("**🔠 选项列映射**")

        opt_count = st.session_state.option_columns_count

        for row_start in range(0, opt_count, 3):
            row_cols = st.columns(3)
            for col_idx in range(3):
                i = row_start + col_idx
                if i < opt_count:
                    letter = chr(65 + i)
                    option_key = f'选项{letter}'
                    current_option = mapping.get(option_key, '[不映射]')

                    option_options = ['[不映射]'] + cols

                    option_index = 0
                    if current_option in cols:
                        option_index = cols.index(current_option) + 1
                    elif current_option == '[不映射]':
                        option_index = 0

                    with row_cols[col_idx]:
                        mapping[option_key] = st.selectbox(
                            f"选项{letter}列",
                            option_options,
                            index=option_index,
                            key=f"opt_map_{letter}"
                        )

    # 检查映射
    st.session_state.column_mapping = mapping
    mapping_errors = check_mapping_duplicates(mapping)

    if mapping_errors:
        st.error("映射配置错误:")
        for error in mapping_errors:
            st.write(error)

    # 操作按钮 - 关键修改：表格显示移出列的缩进
    col_back, col_test, col_next = st.columns([1, 1, 2])

    with col_back:
        if st.button("上一步", use_container_width=True):
            st.session_state.import_step = 'upload'
            st.session_state.show_test_mapping_result = False
            st.rerun()

    with col_test:
        if st.button("测试映射", type="secondary", use_container_width=True):
            clean_map = {k: v for k, v in mapping.items() if v != '[不映射]'}
            try:
                test_df = clean_question_data(df_raw.head(10), clean_map)
                if not test_df.empty:
                    # 保存测试结果到session state
                    st.session_state.test_mapping_df = test_df
                    st.session_state.show_test_mapping_result = True
                    st.success(f"✅ 映射测试成功，生成 {len(test_df)} 行数据")
                else:
                    st.warning("⚠️ 映射测试成功，但未生成有效数据")
                    st.session_state.show_test_mapping_result = False
            except Exception as e:
                st.error(f"❌ 映射测试失败: {str(e)}")
                st.session_state.show_test_mapping_result = False

    with col_next:
        disabled = bool(mapping_errors)
        if st.button("确认并清洗数据", type="primary", use_container_width=True, disabled=disabled):
            clean_map = {k: v for k, v in mapping.items() if v != '[不映射]'}
            cleaned_df = clean_question_data(df_raw, clean_map)

            if not cleaned_df.empty:
                st.session_state.data = cleaned_df
                st.session_state.data_cleaned = True

                warnings = validate_data(cleaned_df)

                if warnings:
                    st.warning("数据质量检查:")
                    for warning in warnings:
                        st.write(f"- {warning}")

                st.session_state.import_step = 'confirm'
                st.rerun()
            else:
                st.error("数据清洗后为空，请检查映射设置")

    # 关键修改：在columns代码块结束后显示测试结果
    if st.session_state.get('show_test_mapping_result', False) and st.session_state.test_mapping_df is not None:
        st.divider()
        with st.expander("📊 查看测试结果详情", expanded=True):
            # 直接使用st.dataframe，确保宽度占满
            display_test_df = st.session_state.test_mapping_df.copy()
            display_test_df = display_test_df.fillna('')

            # 截断显示长文本
            for col in display_test_df.columns:
                display_test_df[col] = display_test_df[col].astype(str).apply(
                    lambda x: x[:50] + '...' if len(x) > 50 else x
                )

            # 直接使用dataframe，确保宽度占满
            st.dataframe(display_test_df, use_container_width=True)
            st.caption(f"测试结果预览（共{len(display_test_df)}行，每单元格最多显示50个字符）")

            # 显示统计信息
            if '题型' in display_test_df.columns:
                st.subheader("📈 测试题型分布")
                type_counts = display_test_df['题型'].value_counts()

                # 使用列显示
                if len(type_counts) > 0:
                    type_cols = st.columns(len(type_counts))
                    for idx, (q_type, count) in enumerate(type_counts.items()):
                        with type_cols[idx]:
                            percentage = (count / len(display_test_df)) * 100
                            st.metric(q_type, count, f"{percentage:.1f}%")
                else:
                    st.info("测试数据中没有识别到题型")

                # 显示题型识别详情
                with st.expander("🔍 题型识别详情", expanded=False):
                    for idx, row in display_test_df.iterrows():
                        st.write(f"**第{idx + 1}题:** {row['题目'][:80]}...")
                        st.write(f"- 题型: {row.get('题型', '未知')}")
                        st.write(f"- 答案: {row.get('答案', '未知')}")
                        if '解析' in row and row['解析']:
                            st.write(f"- 解析: {row['解析'][:100]}...")
                        st.divider()
            else:
                st.info("测试数据中没有识别到题型列")


def render_confirm_step():
    """渲染确认步骤 - 添加取消导入按钮"""
    if st.session_state.data is None:
        st.error("数据未加载")
        st.session_state.import_step = 'upload'
        st.rerun()
        return

    df = st.session_state.data

    st.success("✅ 数据导入成功！")

    # 显示统计信息
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("总题数", len(df))
    col2.metric("题型数量", df['题型'].nunique())
    col3.metric("有解析题目", df['解析'].str.strip().ne('').sum())

    total_questions = len(df)
    estimated_time_seconds = total_questions * 10

    if estimated_time_seconds < 60:
        display_time = f"{estimated_time_seconds}秒"
    elif estimated_time_seconds < 3600:
        minutes = estimated_time_seconds // 60
        seconds = estimated_time_seconds % 60
        if seconds > 0:
            display_time = f"{minutes}分{seconds}秒"
        else:
            display_time = f"{minutes}分钟"
    else:
        hours = estimated_time_seconds // 3600
        minutes = (estimated_time_seconds % 3600) // 60
        if minutes > 0:
            display_time = f"{hours}小时{minutes}分钟"
        else:
            display_time = f"{hours}小时"

    col4.metric("预计刷题时间", display_time, help="按每题10秒计算")

    st.subheader("📊 题型分布分析")

    if st.session_state.type_analysis:
        analysis = st.session_state.type_analysis
        type_counts = analysis['type_counts']

        if type_counts:
            type_cols = st.columns(len(type_counts))
            for idx, (q_type, count) in enumerate(type_counts.items()):
                with type_cols[idx]:
                    percentage = analysis['type_percentages'].get(q_type, 0)
                    st.metric(q_type, f"{count}题", f"{percentage:.1f}%")
        else:
            st.info("暂无题型数据")

        if analysis['potential_issues']:
            st.warning(f"⚠️ 发现 {len(analysis['potential_issues'])} 个可能的题型识别问题")

            with st.expander("查看详情", expanded=False):
                for issue in analysis['potential_issues']:
                    st.write(f"• {issue}")

                st.info("""
                **问题解决方案：**
                1. 如果题型识别错误，建议在原始数据中添加"题型"列
                2. 返回上一步，在映射配置中映射"题型"列
                3. 或者手动调整题目格式，使其更符合题型特征
                """)

            col_fix1, col_fix2 = st.columns(2)
            with col_fix1:
                if st.button("返回调整映射", type="secondary", use_container_width=True):
                    st.session_state.import_step = 'mapping'
                    st.rerun()

            with col_fix2:
                if st.button("继续导入（忽略警告）", type="primary", use_container_width=True):
                    pass
        else:
            st.success("✅ 未发现明显的题型识别问题")
    else:
        type_counts = df['题型'].value_counts()
        if not type_counts.empty:
            type_cols = st.columns(len(type_counts))
            for idx, (q_type, count) in enumerate(type_counts.items()):
                with type_cols[idx]:
                    percentage = (count / len(df)) * 100
                    st.metric(q_type, f"{count}题", f"{percentage:.1f}%")
        else:
            st.info("暂无题型数据")

    st.subheader("📋 清洗后数据预览（每种题型示例）")

    if '题型' in df.columns:
        preview_samples = []
        for q_type in df['题型'].unique():
            type_samples = df[df['题型'] == q_type]
            if len(type_samples) > 0:
                sample = type_samples.sample(1).iloc[0]
                preview_samples.append(sample)

        if preview_samples:
            preview_df = pd.DataFrame(preview_samples)

            display_preview = preview_df.copy()
            for col in display_preview.columns:
                display_preview[col] = display_preview[col].astype(str).apply(
                    lambda x: x[:30] + '..' if len(x) > 30 else x
                )

            st.dataframe(display_preview, use_container_width=True)
            st.caption(f"每种题型预览1题（共{len(preview_df)}题），共{len(df)}行数据")
        else:
            render_preview_table(df.fillna(''), truncate_chars=30, show_all=True)
    else:
        render_preview_table(df.fillna(''), truncate_chars=30, show_all=True)

    # 题库保存选项 - 添加取消导入按钮
    st.subheader("💾 题库保存")

    default_bank_name = ""
    if st.session_state.current_file_name:
        default_bank_name = st.session_state.current_file_name.split('.')[0]
    elif st.session_state.current_bank_name:
        default_bank_name = st.session_state.current_bank_name
    else:
        default_bank_name = "新题库"

    bank_name = st.text_input(
        "题库名称",
        value=default_bank_name,
        help="为题库设置一个名称，便于管理"
    )

    # 添加取消导入按钮，使用三列布局
    col_save, col_temp, col_cancel = st.columns(3)

    with col_save:
        if st.button("保存并激活题库", type="primary", use_container_width=True):
            bank_id = save_question_bank(df, st.session_state.current_file_name, bank_name)
            if bank_id:
                if activate_question_bank(bank_id):
                    st.session_state.current_bank_name = bank_name
                    st.session_state.current_bank_file = st.session_state.current_file_name
                    st.session_state.current_bank_id = bank_id

                    st.session_state.current_page = 'practice'
                    st.session_state.import_step = 'upload'
                    st.success(f"题库 '{bank_name}' 已保存并激活！")
                    time.sleep(1)
                    st.rerun()

    with col_temp:
        if st.button("仅使用本次数据", type="secondary", use_container_width=True):
            if st.session_state.current_file_name:
                st.session_state.current_bank_name = st.session_state.current_file_name.split('.')[0]
                st.session_state.current_bank_file = st.session_state.current_file_name
                st.session_state.current_bank_id = None

            st.session_state.current_page = 'practice'
            st.session_state.import_step = 'upload'
            st.success("使用本次导入的数据")
            time.sleep(1)
            st.rerun()

    # 添加取消导入按钮
    with col_cancel:
        if st.button("取消导入", type="secondary", use_container_width=True):
            st.session_state.import_step = 'upload'
            st.session_state.data = None
            st.session_state.original_data = None
            st.session_state.current_file_name = None
            st.session_state.column_mapping = {}
            st.success("已取消导入")
            time.sleep(1)
            st.rerun()


def render_bank_management():
    """渲染题库管理页面"""
    st.header("📚 题库管理")

    banks = get_all_question_banks()

    col_add, col_stats = st.columns([1, 3])
    with col_add:
        if st.button("📥 导入新题库", type="primary", use_container_width=True):
            st.session_state.current_page = 'import'
            st.rerun()

    with col_stats:
        if banks:
            active_banks = [b for b in banks if b['is_active'] == 1]
            if active_banks:
                active_bank = active_banks[0]
                # 使用文件名显示函数
                display_name = truncate_filename(active_bank['bank_name'], 30)
                st.info(f"当前使用: {display_name} ({active_bank['total_questions']}题)")

    if banks:
        st.subheader("📋 题库列表")

        for bank in banks:
            with st.container():
                col1, col2, col3, col4 = st.columns([4, 2, 1, 1])

                with col1:
                    if bank['is_active']:
                        st.markdown(f"**✅ {bank['bank_name']}**")
                    else:
                        st.markdown(f"**📂 {bank['bank_name']}**")

                    # 使用文件名显示函数
                    display_file = truncate_filename(bank['file_name'], 25)
                    st.caption(f"文件: {display_file} | {bank['total_questions']}题")

                    if bank['question_types']:
                        type_str = ", ".join([f"{k}:{v}" for k, v in bank['question_types'].items()])
                        st.caption(f"题型: {type_str}")

                with col2:
                    if bank['import_time']:
                        import_date = bank['import_time'].split()[0] if isinstance(bank['import_time'], str) else bank[
                            'import_time']
                        st.caption(f"导入: {import_date}")

                with col3:
                    if not bank['is_active']:
                        if st.button("使用", key=f"use_{bank['id']}", use_container_width=True):
                            if activate_question_bank(bank['id']):
                                df = load_questions_from_bank(bank['id'])
                                if not df.empty:
                                    st.session_state.data = df
                                    st.session_state.current_file_name = bank['file_name']
                                    st.session_state.current_bank_name = bank['bank_name']
                                    st.session_state.current_bank_file = bank['file_name']
                                    st.session_state.current_bank_id = bank['id']
                                    st.success(f"已切换到题库: {bank['bank_name']}")
                                    time.sleep(1)
                                    st.rerun()

                with col4:
                    if st.button("删除", key=f"del_{bank['id']}", type="secondary", use_container_width=True):
                        if delete_question_bank(bank['id']):
                            st.success(f"已删除题库: {bank['bank_name']}")
                            time.sleep(1)
                            st.rerun()

                st.divider()
    else:
        st.info("暂无题库，请先导入题库")

        st.markdown("""
        ### 💡 题库管理功能说明

        1. **导入题库**：点击上方"导入新题库"按钮，导入您的题库文件
        2. **保存题库**：导入时会自动保存到题库库，避免重复导入
        3. **切换题库**：在题库列表中点击"使用"按钮切换不同题库
        4. **删除题库**：可以删除不再需要的题库
        5. **当前题库**：标有✅的为当前正在使用的题库

        题库管理功能让您可以轻松管理多个题库，无需重复导入相同文件。
        """)


def render_progress_management():
    """渲染学习进度管理页面"""
    st.header("📋 学习进度管理")

    progress_list = get_all_study_progress()

    if progress_list:
        st.info(f"您有 {len(progress_list)} 个未完成的刷题进度")

        for progress in progress_list:
            with st.container():
                col1, col2, col3, col4 = st.columns([3, 2, 2, 1])

                with col1:
                    st.markdown(f"**{progress['bank_name']}**")
                    mode_text = "顺序刷题" if progress['practice_mode'] == 'sequential' else "随机刷题" if progress[
                                                                                                               'practice_mode'] == 'random' else "错题重练"
                    st.caption(f"{mode_text} | 进度: {progress['current_index'] + 1}/{progress['total_questions']}题")

                with col2:
                    if progress['start_time']:
                        start_date = progress['start_time'].split()[0] if isinstance(progress['start_time'], str) else \
                        progress['start_time']
                        st.caption(f"开始: {start_date}")

                with col3:
                    if progress['last_update']:
                        last_update = progress['last_update'].split()[0] if isinstance(progress['last_update'],
                                                                                       str) else progress['last_update']
                        st.caption(f"最后更新: {last_update}")

                with col4:
                    col_cont, col_del = st.columns(2)
                    with col_cont:
                        if st.button("继续", key=f"cont_{progress['id']}", use_container_width=True):
                            # 加载题库
                            df = load_questions_from_bank(progress['bank_id'])
                            if not df.empty:
                                st.session_state.data = df
                                st.session_state.current_file_name = progress['file_name']
                                st.session_state.current_bank_name = progress['bank_name']
                                st.session_state.current_bank_file = progress['file_name']
                                st.session_state.current_bank_id = progress['bank_id']
                                st.session_state.practice_mode = progress['practice_mode']
                                st.session_state.continue_progress = True
                                st.session_state.current_progress_id = progress['id']

                                # 确保question_results是列表类型
                                if 'question_results' in progress:
                                    if isinstance(progress['question_results'], str):
                                        try:
                                            progress['question_results'] = json.loads(progress['question_results'])
                                        except:
                                            progress['question_results'] = []
                                else:
                                    progress['question_results'] = []

                                # 确保total_questions存在
                                if 'total_questions' not in progress:
                                    progress['total_questions'] = len(df)

                                # 开始刷题，继续进度
                                start_quiz(progress['practice_mode'], True, progress)
                                st.rerun()
                    with col_del:
                        if st.button("删除", key=f"del_prog_{progress['id']}", type="secondary",
                                     use_container_width=True):
                            if delete_study_progress(progress['id']):
                                st.success("已删除进度")
                                time.sleep(0.5)
                                st.rerun()

                st.divider()
    else:
        st.info("暂无学习进度记录")
        st.markdown("""
        ### 💡 学习进度功能说明

        1. **自动保存**：刷题过程中会自动保存进度
        2. **继续学习**：可以继续上次未完成的刷题
        3. **多进度管理**：支持多个题库的刷题进度
        4. **进度清理**：可以删除不再需要的进度记录

        系统会在以下情况自动保存进度：
        - 每答完一题自动保存
        - 退出刷题时自动保存
        - 刷新页面时自动保存
        """)

    # 操作按钮
    col_back, col_clear = st.columns(2)
    with col_back:
        if st.button("返回", type="secondary", use_container_width=True):
            st.session_state.current_page = 'practice'
            st.rerun()
    with col_clear:
        if st.button("清理所有已完成进度", type="secondary", use_container_width=True):
            # 这里可以添加清理已完成进度的功能
            st.info("该功能正在开发中")


def render_practice_page():
    """渲染刷题页面"""
    # 检查是否有未完成的进度
    progress_list = get_all_study_progress()
    has_progress = len(progress_list) > 0

    if has_progress and not st.session_state.continue_progress:
        st.info(f"📋 您有 {len(progress_list)} 个未完成的刷题进度")
        if st.button("查看并继续上次进度", type="primary"):
            st.session_state.current_page = 'progress'
            st.rerun()
        st.divider()

    if st.session_state.data is None:
        active_bank = get_active_question_bank()
        if active_bank:
            df = load_questions_from_bank(active_bank['id'])
            if not df.empty:
                st.session_state.data = df
                st.session_state.current_file_name = active_bank['file_name']
                st.session_state.current_bank_name = active_bank['bank_name']
                st.session_state.current_bank_file = active_bank['file_name']
                st.session_state.current_bank_id = active_bank['id']
        else:
            banks = get_all_question_banks()
            if banks:
                df = load_questions_from_bank(banks[0]['id'])
                if not df.empty:
                    st.session_state.data = df
                    st.session_state.current_file_name = banks[0]['file_name']
                    st.session_state.current_bank_name = banks[0]['bank_name']
                    st.session_state.current_bank_file = banks[0]['file_name']
                    st.session_state.current_bank_id = banks[0]['id']
                    activate_question_bank(banks[0]['id'])

    if st.session_state.data is None:
        st.info("请先导入或选择题库")
        col1, col2 = st.columns(2)
        with col1:
            if st.button("📂 导入题库"):
                st.session_state.current_page = 'import'
                st.rerun()
        with col2:
            if st.button("📚 管理题库"):
                st.session_state.current_page = 'banks'
                st.rerun()
        return

    st.header("📚 开始刷题")

    df = st.session_state.data
    question_count = len(df)

    if st.session_state.current_bank_name:
        bank_name = st.session_state.current_bank_name
    else:
        active_bank = get_active_question_bank()
        if active_bank:
            bank_name = active_bank['bank_name']
            st.session_state.current_bank_name = bank_name
        else:
            bank_name = "未命名题库"

    # 使用文件名显示函数
    display_bank_name = truncate_filename(bank_name, 30)
    st.info(f"当前题库: **{display_bank_name}** ({question_count}题)")

    if st.session_state.current_file_name and st.session_state.current_file_name != bank_name:
        display_file = truncate_filename(st.session_state.current_file_name, 40)
        st.caption(f"文件: {display_file}")

    # 关键修复：在错题重练模式设置页面就显示返回按钮
    if (hasattr(st.session_state, 'practice_mode') and
            st.session_state.practice_mode == 'review' and
            st.session_state.original_bank_before_review and
            not st.session_state.quiz_active):  # 新增：只在非刷题状态下显示
        col_back, col_info = st.columns([1, 3])
        with col_back:
            if st.button("🔙 返回原题库", type="secondary", use_container_width=True):
                original_bank = st.session_state.original_bank_before_review
                active_bank = get_active_question_bank()

                if not active_bank or original_bank['id'] != active_bank['id']:
                    if activate_question_bank(original_bank['id']):
                        df = load_questions_from_bank(original_bank['id'])
                        if not df.empty:
                            st.session_state.data = df
                            st.session_state.current_file_name = original_bank['file']
                            st.session_state.current_bank_name = original_bank['name']
                            st.session_state.current_bank_file = original_bank['file']
                            st.session_state.current_bank_id = original_bank['id']
                            st.session_state.review_mode = False
                            st.session_state.practice_mode = None  # 重置模式
                            st.session_state.original_bank_before_review = None  # 清空原题库信息
                            st.success(f"已切换回原题库: {original_bank['name']}")
                            time.sleep(1)
                            st.rerun()
                else:
                    # 重新加载原题库数据
                    df = load_questions_from_bank(original_bank['id'])
                    if not df.empty:
                        st.session_state.data = df
                        st.session_state.current_file_name = original_bank['file']
                        st.session_state.current_bank_name = original_bank['name']
                        st.session_state.current_bank_file = original_bank['file']
                        st.session_state.current_bank_id = original_bank['id']
                        st.session_state.review_mode = False
                        st.session_state.practice_mode = None  # 重置模式
                        st.session_state.original_bank_before_review = None  # 清空原题库信息
                        st.rerun()

        with col_info:
            st.caption(f"当前为错题本练习模式，原题库: {st.session_state.original_bank_before_review['name']}")

    # 原有的错题重练模式返回按钮（刷题中显示）
    elif st.session_state.review_mode and st.session_state.original_bank_before_review:
        col_back, col_info = st.columns([1, 3])
        with col_back:
            if st.button("🔙 返回原题库", type="secondary", use_container_width=True):
                original_bank = st.session_state.original_bank_before_review
                active_bank = get_active_question_bank()

                if original_bank['id'] != active_bank['id']:
                    if activate_question_bank(original_bank['id']):
                        df = load_questions_from_bank(original_bank['id'])
                        if not df.empty:
                            st.session_state.data = df
                            st.session_state.current_file_name = original_bank['file']
                            st.session_state.current_bank_name = original_bank['name']
                            st.session_state.current_bank_file = original_bank['file']
                            st.session_state.current_bank_id = original_bank['id']
                            st.session_state.review_mode = False
                            st.success(f"已切换回原题库: {original_bank['name']}")
                            time.sleep(1)
                            st.rerun()
                else:
                    df = load_questions_from_bank(original_bank['id'])
                    if not df.empty:
                        st.session_state.data = df
                        st.session_state.current_file_name = original_bank['file']
                        st.session_state.current_bank_name = original_bank['name']
                        st.session_state.current_bank_file = original_bank['file']
                        st.session_state.current_bank_id = original_bank['id']
                        st.session_state.review_mode = False
                        st.rerun()

        with col_info:
            st.caption(f"当前为错题本练习模式，原题库: {st.session_state.original_bank_before_review['name']}")

    st.subheader("1. 选择刷题模式")
    mode_col1, mode_col2, mode_col3 = st.columns(3)

    with mode_col1:
        if st.button("📖 顺序刷题", use_container_width=True, help="按顺序刷题"):
            st.session_state.practice_mode = 'sequential'
            st.rerun()

    with mode_col2:
        if st.button("🎲 随机刷题", use_container_width=True, help="随机抽取题目"):
            st.session_state.practice_mode = 'random'
            st.rerun()

    with mode_col3:
        wrong_list = get_wrong_questions()
        if st.button("📕 错题重练", use_container_width=True,
                     help="专门练习错题本中的题目", disabled=len(wrong_list) == 0):
            wrong_df = pd.DataFrame(wrong_list)
            st.session_state.data = wrong_df
            st.session_state.current_file_name = "错题本"
            st.session_state.current_bank_name = "错题本"
            st.session_state.practice_mode = 'review'
            st.session_state.wrong_book_random_mode = False

            # 保存原题库信息
            if not st.session_state.original_bank_before_review:
                active_bank = get_active_question_bank()
                if active_bank:
                    st.session_state.original_bank_before_review = {
                        'id': active_bank['id'],
                        'name': active_bank['bank_name'],
                        'file': active_bank['file_name']
                    }

            st.rerun()

    if st.session_state.practice_mode:
        render_practice_settings()
    else:
        st.subheader("📊 当前题库信息")

        col_info1, col_info2, col_info3 = st.columns(3)
        with col_info1:
            st.metric("总题数", question_count)
        with col_info2:
            if '题型' in df.columns:
                st.metric("题型数量", df['题型'].nunique())
            else:
                st.metric("题型数量", "未知")
        with col_info3:
            file_name = st.session_state.current_file_name or "未命名"
            # 使用文件名显示函数
            display_name = truncate_filename(file_name, 20)
            st.metric("文件", display_name)
            if len(file_name) > 20:
                st.caption(f"完整文件名: {file_name}")

        if '题型' in df.columns:
            st.subheader("题型分布")
            type_counts = df['题型'].value_counts()
            for q_type, count in type_counts.items():
                percentage = (count / question_count) * 100
                st.progress(count / question_count, text=f"{q_type}: {count}题 ({percentage:.1f}%)")


def render_practice_settings():
    """渲染刷题设置 - 优化错题重练界面"""
    if not st.session_state.practice_mode:
        return

    df = st.session_state.data

    mode_titles = {
        'sequential': '📖 顺序刷题设置',
        'random': '🎲 随机刷题设置',
        'review': '📕 错题重练设置'
    }

    st.subheader(mode_titles.get(st.session_state.practice_mode, '刷题设置'))

    # 修改：错题重练的题库筛选功能 - 改为下拉列表单选方式
    if st.session_state.practice_mode == 'review':
        # 获取所有有错题的题库
        wrong_files = get_wrong_book_files()

        col_filter1, col_filter2 = st.columns(2)

        with col_filter1:
            if wrong_files:
                # 创建选项：全部 + 具体题库
                filter_options = ['全部'] + wrong_files

                # 获取当前选中的值
                current_filter = st.session_state.get('wrong_book_filter', '全部')

                selected_filter = st.selectbox(
                    "选择题库",
                    filter_options,
                    index=filter_options.index(current_filter) if current_filter in filter_options else 0,
                    help="选择要重练错题的题库"
                )
                st.session_state.wrong_book_filter = selected_filter
            else:
                st.info("暂无错题记录")
                st.session_state.wrong_book_filter = '全部'
                st.selectbox("选择题库", ["全部"], index=0, disabled=True)

        with col_filter2:
            all_types = df['题型'].unique()
            # 关键修复：错题重练模式默认选中所有题型
            default_types = list(all_types) if len(all_types) > 0 else []
            selected = st.multiselect(
                "选择题型",
                all_types,
                default=default_types,  # 默认选中所有题型
                help="选择要练习的题型"
            )
            st.session_state.selected_types = selected

    else:  # 顺序刷题和随机刷题模式
        col_set1, col_set2 = st.columns(2)

        with col_set1:
            all_types = df['题型'].unique()
            selected = st.multiselect(
                "选择题型",
                all_types,
                default=all_types if st.session_state.practice_mode != 'review' else [],
                help="选择要练习的题型"
            )
            st.session_state.selected_types = selected

        with col_set2:
            st.session_state.time_limit = st.slider(
                "每题限时(秒)",
                10, 300, 30,
                help="每道题的回答时间限制"
            )

    # 题目数量设置 - 所有模式都支持（使用联动组件）
    st.subheader("2. 题目数量设置")

    if st.session_state.practice_mode == 'review':
        # 错题重练模式
        wrong_list = get_wrong_questions()

        # 筛选逻辑
        filtered_wrong_list = []
        for wrong in wrong_list:
            # 题型筛选
            q_type = wrong.get('题型', '')
            if st.session_state.selected_types and q_type not in st.session_state.selected_types:
                continue

            # 题库筛选
            file_name = wrong.get('_file_name', '')
            if (hasattr(st.session_state, 'wrong_book_filter') and
                    st.session_state.wrong_book_filter and
                    st.session_state.wrong_book_filter != '全部' and
                    file_name != st.session_state.wrong_book_filter):
                continue

            filtered_wrong_list.append(wrong)

        wrong_count = len(filtered_wrong_list)
        max_questions = wrong_count

        if wrong_count > 0 and st.session_state.wrong_book_random_mode:
            # 随机模式需要设置题目数量
            if wrong_count == 0:
                st.warning("没有符合条件的错题")
                st.session_state.question_count = 0
            else:
                # ==========================================
                # 使用交叉赋值方案实现双向绑定
                # ==========================================

                # 1. 状态管理
                if 'shared_count_review' not in st.session_state:
                    st.session_state.shared_count_review = min(10, max_questions)

                # 确保组件key初始化
                if '_slider_key_review' not in st.session_state:
                    st.session_state._slider_key_review = st.session_state.shared_count_review
                if '_input_key_review' not in st.session_state:
                    st.session_state._input_key_review = st.session_state.shared_count_review

                # 2. 交叉赋值回调函数
                def callback_slider_review():
                    # 1. 获取滑块的新值
                    new_value = st.session_state._slider_key_review
                    # 2. 更新总司令
                    st.session_state.shared_count_review = new_value
                    st.session_state.question_count = new_value
                    # 3. 强制更新输入框的key
                    st.session_state._input_key_review = new_value

                def callback_input_review():
                    # 1. 获取输入框的新值
                    new_value = st.session_state._input_key_review
                    # 2. 更新总司令
                    st.session_state.shared_count_review = new_value
                    st.session_state.question_count = new_value
                    # 3. 强制更新滑块的key
                    st.session_state._slider_key_review = new_value

                st.info(f"请输入或选择题目数量 (1-{max_questions})")

                # 3. 界面布局 - 修复警告：移除value参数
                col_slider, col_input = st.columns(2)

                with col_slider:
                    # 使用key来控制值，不传递value参数
                    st.slider(
                        "题目数量 (滑块)",
                        min_value=1,
                        max_value=max_questions,
                        # 注意：这里移除了value参数，值完全由key控制
                        key="_slider_key_review",
                        on_change=callback_slider_review
                    )

                with col_input:
                    # 使用key来控制值，不传递value参数
                    st.number_input(
                        "题目数量 (输入)",
                        min_value=1,
                        max_value=max_questions,
                        step=1,
                        # 注意：这里移除了value参数，值完全由key控制
                        key="_input_key_review",
                        on_change=callback_input_review
                    )

                # 4. 添加鼠标滚轮支持
                components.html(
                    """
                    <script>
                    const setupWheelClicker = () => {
                        const doc = window.parent.document;

                        const handleWheel = (e) => {
                            const input = e.target;
                            if (input.type !== 'number') return;

                            e.preventDefault();

                            // 寻找 Streamlit 包装容器
                            const container = input.closest('[data-testid="stNumberInput"]');
                            if (!container) return;

                            // 寻找加减按钮
                            const upBtn = container.querySelector('button[data-testid="stNumberInputStepUp"]');
                            const downBtn = container.querySelector('button[data-testid="stNumberInputStepDown"]');

                            if (!upBtn || !downBtn) return;

                            // 模拟点击
                            if (e.deltaY < 0) {
                                upBtn.click(); 
                            } else {
                                downBtn.click(); 
                            }
                        };

                        const addListeners = () => {
                            const inputs = doc.querySelectorAll('input[type="number"]');
                            inputs.forEach(input => {
                                // 避免重复绑定
                                if (!input.dataset.wheelBound) {
                                    input.addEventListener('wheel', handleWheel, { passive: false });
                                    input.dataset.wheelBound = "true";
                                }
                            });
                        };

                        // 启动监听
                        addListeners();
                        const observer = new MutationObserver(() => addListeners());
                        observer.observe(doc.body, { childList: true, subtree: true });
                    };

                    setTimeout(setupWheelClicker, 1000);
                    </script>
                    """,
                    height=0
                )

                st.success(f"当前题目数量: {st.session_state.shared_count_review}")

        elif wrong_count > 0:
            # 顺序模式，使用所有错题
            st.session_state.question_count = wrong_count
            st.info(f"将顺序练习所有 {wrong_count} 道错题")

    else:
        # 顺序刷题和随机刷题模式
        filtered_df = df[df['题型'].isin(st.session_state.selected_types)] if st.session_state.selected_types else df
        max_questions = len(filtered_df)

        if st.session_state.practice_mode == 'random':
            default_count = min(20, max_questions)
        else:  # sequential
            default_count = max_questions

        # ==========================================
        # 使用交叉赋值方案实现双向绑定
        # ==========================================

        # 1. 状态管理
        if 'shared_count_regular' not in st.session_state:
            st.session_state.shared_count_regular = default_count

        # 确保组件key初始化
        if '_slider_key_regular' not in st.session_state:
            st.session_state._slider_key_regular = st.session_state.shared_count_regular
        if '_input_key_regular' not in st.session_state:
            st.session_state._input_key_regular = st.session_state.shared_count_regular

        # 2. 交叉赋值回调函数
        def callback_slider_regular():
            # 1. 获取滑块的新值
            new_value = st.session_state._slider_key_regular
            # 2. 更新总司令
            st.session_state.shared_count_regular = new_value
            st.session_state.question_count = new_value
            # 3. 强制更新输入框的key
            st.session_state._input_key_regular = new_value

        def callback_input_regular():
            # 1. 获取输入框的新值
            new_value = st.session_state._input_key_regular
            # 2. 更新总司令
            st.session_state.shared_count_regular = new_value
            st.session_state.question_count = new_value
            # 3. 强制更新滑块的key
            st.session_state._slider_key_regular = new_value

        st.info(f"请输入或选择题目数量 (1-{max_questions})")

        # 3. 界面布局 - 修复警告：移除value参数
        col_slider, col_input = st.columns(2)

        with col_slider:
            # 使用key来控制值，不传递value参数
            st.slider(
                "题目数量 (滑块)",
                min_value=1,
                max_value=max_questions,
                # 注意：这里移除了value参数，值完全由key控制
                key="_slider_key_regular",
                on_change=callback_slider_regular
            )

        with col_input:
            # 使用key来控制值，不传递value参数
            st.number_input(
                "题目数量 (输入)",
                min_value=1,
                max_value=max_questions,
                step=1,
                # 注意：这里移除了value参数，值完全由key控制
                key="_input_key_regular",
                on_change=callback_input_regular
            )

        # 4. 添加鼠标滚轮支持
        components.html(
            """
            <script>
            const setupWheelClicker = () => {
                const doc = window.parent.document;

                const handleWheel = (e) => {
                    const input = e.target;
                    if (input.type !== 'number') return;

                    e.preventDefault();

                    // 寻找 Streamlit 包装容器
                    const container = input.closest('[data-testid="stNumberInput"]');
                    if (!container) return;

                    // 寻找加减按钮
                    const upBtn = container.querySelector('button[data-testid="stNumberInputStepUp"]');
                    const downBtn = container.querySelector('button[data-testid="stNumberInputStepDown"]');

                    if (!upBtn || !downBtn) return;

                    // 模拟点击
                    if (e.deltaY < 0) {
                        upBtn.click(); 
                    } else {
                        downBtn.click(); 
                    }
                };

                const addListeners = () => {
                    const inputs = doc.querySelectorAll('input[type="number"]');
                    inputs.forEach(input => {
                        // 避免重复绑定
                        if (!input.dataset.wheelBound) {
                            input.addEventListener('wheel', handleWheel, { passive: false });
                            input.dataset.wheelBound = "true";
                        }
                    });
                };

                // 启动监听
                addListeners();
                const observer = new MutationObserver(() => addListeners());
                observer.observe(doc.body, { childList: true, subtree: true });
            };

            setTimeout(setupWheelClicker, 1000);
            </script>
            """,
            height=0
        )

        st.success(f"当前题目数量: {st.session_state.shared_count_regular}")

    with st.expander("⚙️ 高级选项"):
        col_adv1, col_adv2 = st.columns(2)
        with col_adv1:
            st.session_state.shuffle_mode = st.checkbox(
                "随机打乱选项顺序",
                value=st.session_state.shuffle_mode,
                help="每次显示题目时随机打乱选项顺序"
            )
        with col_adv2:
            if st.session_state.practice_mode != 'review':
                st.session_state.auto_timeout = st.checkbox(
                    "超时自动提交",
                    value=True,
                    help="超时后自动提交当前答案"
                )

    # 键盘控制选项 - 移除大区域提示
    with st.expander("⌨️ 键盘控制设置"):
        col_key1, col_key2 = st.columns(2)
        with col_key1:
            st.session_state.keyboard_control = st.checkbox(
                "启用键盘控制",
                value=st.session_state.keyboard_control,
                help="启用键盘控制答题（数字键选择选项，Enter提交）"
            )
        with col_key2:
            if st.session_state.keyboard_control:
                st.info("📝 使用说明：\n• 数字键1-6选择对应选项\n• Enter键提交答案\n• ← → 键切换题目")
            else:
                st.info("禁用键盘控制")

    st.divider()
    col_start, col_back = st.columns([2, 1])

    with col_start:
        disabled = False
        if st.session_state.practice_mode == 'review':
            # 检查是否有符合条件的错题
            wrong_list = get_wrong_questions()
            filtered_count = 0
            for wrong in wrong_list:
                q_type = wrong.get('题型', '')
                if st.session_state.selected_types and q_type not in st.session_state.selected_types:
                    continue
                if (hasattr(st.session_state, 'wrong_book_filter') and
                        st.session_state.wrong_book_filter and
                        st.session_state.wrong_book_filter != '全部'):
                    file_name = wrong.get('_file_name', '')
                    if file_name != st.session_state.wrong_book_filter:
                        continue
                filtered_count += 1

            if filtered_count == 0:
                disabled = True
                st.warning("没有符合条件的错题")

        if st.button("🚀 开始刷题", type="primary", use_container_width=True, disabled=disabled):
            if not st.session_state.selected_types:
                st.error("请至少选择一种题型")
            else:
                start_quiz(st.session_state.practice_mode)
                st.rerun()

    with col_back:
        if st.button("返回", type="secondary", use_container_width=True):
            st.session_state.practice_mode = None
            st.rerun()


def find_question_in_dataframe(df, question_text):
    """在DataFrame中查找题目"""
    if df is None or df.empty:
        return None

    question_text_clean = str(question_text).strip()

    # 尝试完全匹配
    mask = df['题目'].astype(str).str.strip() == question_text_clean
    if mask.any():
        return df[mask].iloc[0]

    # 尝试部分匹配（前100个字符）
    if len(question_text_clean) > 100:
        question_part = question_text_clean[:100]
        for idx, row in df.iterrows():
            if str(row['题目']).strip().startswith(question_part):
                return row

    return None


def find_question_by_mode(result_index, question_text):
    """根据刷题模式查找题目"""
    row = None

    # 尝试随机模式
    if hasattr(st.session_state, 'random_mode') and st.session_state.random_mode:
        if hasattr(st.session_state, 'random_indices') and result_index < len(st.session_state.random_indices):
            original_idx = st.session_state.random_indices[result_index]
            if st.session_state.data is not None:
                row = st.session_state.data.loc[original_idx]

    # 尝试顺序模式
    elif hasattr(st.session_state, 'quiz_queue_indices') and result_index < len(st.session_state.quiz_queue_indices):
        original_idx = st.session_state.quiz_queue_indices[result_index]
        if st.session_state.data is not None:
            row = st.session_state.data.loc[original_idx]

    return row


def render_answer_card_detail_enhanced():
    """增强的答题卡详情页面 - 添加题目导航功能"""
    if not st.session_state.question_results or st.session_state.jump_to_question is None:
        return

    result_index = st.session_state.jump_to_question
    if result_index < 0 or result_index >= len(st.session_state.question_results):
        st.error("题目索引无效")
        return

    result = st.session_state.question_results[result_index]

    st.subheader(f"📋 第{result_index + 1}题详情")

    # 显示导航按钮
    col_nav1, col_nav2, col_nav3 = st.columns([1, 2, 1])

    with col_nav1:
        if result_index > 0:
            if st.button("⬅️ 上一题", use_container_width=True):
                st.session_state.jump_to_question = result_index - 1
                st.rerun()

    with col_nav2:
        if st.button("📋 返回答题卡", use_container_width=True):
            st.session_state.show_answer_card_detail = False
            st.session_state.jump_to_question = None
            st.rerun()

    with col_nav3:
        if result_index < len(st.session_state.question_results) - 1:
            if st.button("➡️ 下一题", use_container_width=True):
                st.session_state.jump_to_question = result_index + 1
                st.rerun()

    # 尝试多种方式获取题目数据
    row = None

    # 方式1：从原始数据备份中查找
    if hasattr(st.session_state, 'original_data_backup'):
        df = st.session_state.original_data_backup
        row = find_question_in_dataframe(df, result['question'])

    # 方式2：从当前数据中查找
    if row is None and st.session_state.data is not None:
        df = st.session_state.data
        row = find_question_in_dataframe(df, result['question'])

    # 方式3：根据刷题模式查找
    if row is None:
        row = find_question_by_mode(result_index, result['question'])

    if row is not None:
        render_unified_question(
            row,
            show_result=True,
            user_answer=result['user'],
            correct_answer=result['correct'],
            is_correct=result['is_correct'],
            is_detail_view=True,
            question_index=result_index
        )
    else:
        # 显示简化的详情（没有原题，只有结果）
        st.warning("无法加载原题内容，但答题记录如下：")
        st.write(f"**题目:** {result['question'][:200]}...")
        st.write(f"**你的答案:** {result['user']}")
        st.write(f"**正确答案:** {result['correct']}")
        st.write(f"**结果:** {'✅ 正确' if result['is_correct'] else '❌ 错误'}")
        st.write(f"**用时:** {result['time']}秒")

        if 'explanation' in result and result['explanation']:
            st.write(f"**解析:** {result['explanation']}")

    # 添加底部的额外导航按钮
    st.divider()
    col_extra1, col_extra2, col_extra3 = st.columns([1, 2, 1])

    with col_extra1:
        if result_index > 0:
            if st.button("⬅️ 上一题 (底部)",
                         key=f"prev_bottom_{result_index}",
                         use_container_width=True):
                st.session_state.jump_to_question = result_index - 1
                st.rerun()

    with col_extra2:
        # 显示当前进度
        st.caption(f"第 {result_index + 1} / {len(st.session_state.question_results)} 题")

        # 添加快速跳转
        new_index = st.number_input(
            "跳转到题目:",
            min_value=1,
            max_value=len(st.session_state.question_results),
            value=result_index + 1,
            key=f"jump_input_{result_index}",
            help="输入题号后按回车跳转"
        )
        if new_index - 1 != result_index:
            st.session_state.jump_to_question = new_index - 1
            st.rerun()

    with col_extra3:
        if result_index < len(st.session_state.question_results) - 1:
            if st.button("➡️ 下一题 (底部)",
                         key=f"next_bottom_{result_index}",
                         use_container_width=True):
                st.session_state.jump_to_question = result_index + 1
                st.rerun()


def setup_answer_card_interaction():
    """设置答题卡交互的JavaScript代码"""
    js_code = """
    <script>
    // 设置全局函数供答题卡调用
    window.answerCardClickHandler = function(index) {
        console.log('答题卡点击:', index);

        // 使用Streamlit的setComponentValue方法
        window.parent.postMessage({
            'type': 'streamlit:setComponentValue',
            'value': index,
            'key': 'answer_card_index'
        }, '*');
    };

    // 重写答题卡点击处理函数
    function handleAnswerCardClick(index) {
        window.answerCardClickHandler(index);
    }
    </script>
    """
    components.html(js_code, height=0)


def render_answer_card():
    """渲染答题卡 - 修复题目索引映射"""
    setup_answer_card_interaction()
    if not st.session_state.question_results:
        return

    st.subheader("📋 答题卡")

    # 修复：确保每个结果都有正确的原始索引
    for i, result in enumerate(st.session_state.question_results):
        if 'original_index' not in result:
            result['original_index'] = get_original_question_index(i)

    # 检查是否需要显示题目详情
    if st.session_state.show_answer_card_detail and st.session_state.jump_to_question is not None:
        render_answer_card_detail_enhanced()
        return

    results = st.session_state.question_results
    total = len(results)

    # 创建答题卡网格
    cols_per_row = 10
    rows = (total + cols_per_row - 1) // cols_per_row

    for row in range(rows):
        cols = st.columns(cols_per_row)
        for col in range(cols_per_row):
            idx = row * cols_per_row + col
            if idx < total:
                result = results[idx]
                with cols[col]:
                    if result['is_correct']:
                        badge_color = "#4CAF50"
                        badge_text = f"{idx + 1} ✅"
                    else:
                        badge_color = "#f44336"
                        badge_text = f"{idx + 1} ❌"

                    # 创建可点击的题号
                    badge_html = f"""
                    <div style='
                        background: {badge_color};
                        color: white;
                        border-radius: 5px;
                        padding: 5px;
                        text-align: center;
                        cursor: pointer;
                        margin: 2px;
                        transition: all 0.2s ease;
                    ' 
                    onclick='handleAnswerCardClick({idx})'>
                        {badge_text}
                    </div>
                    """
                    components.html(badge_html, height=50)

    # JavaScript处理点击事件
    js_code = f"""
    <script>
    function handleAnswerCardClick(index) {{
        // 发送消息到Streamlit
        const data = {{
            index: index,
            type: 'answer_card_click'
        }};

        // 发送到父窗口
        window.parent.postMessage(data, '*');

        // 直接触发Streamlit回调
        console.log('答题卡点击:', index);

        // 设置一个隐藏的表单字段来传递数据
        const input = document.createElement('input');
        input.type = 'hidden';
        input.name = 'answer_card_index';
        input.value = index;
        input.id = 'answer_card_index_input';

        // 添加到页面并提交表单
        document.body.appendChild(input);

        // 触发Streamlit的重新运行
        window.parent.postMessage({{'type': 'streamlit:setComponentValue', 'value': index}}, '*');
    }}

    // 监听消息
    window.addEventListener('message', function(event) {{
        if (event.data.type === 'answer_card_click') {{
            // 处理答题卡点击
            console.log('收到答题卡点击消息:', event.data.index);
        }}
    }});
    </script>
    """
    components.html(js_code, height=0)

    # 监听JavaScript消息 - 使用自定义组件值
    # 创建一个按钮来捕获点击事件
    if st.button("刷新答题卡状态", key="refresh_answer_card", type="secondary", use_container_width=True):
        st.rerun()

    # 使用会话状态来跟踪点击
    if st.session_state.get('answer_card_clicked') is not None:
        clicked_index = st.session_state.answer_card_clicked
        st.session_state.jump_to_question = clicked_index
        st.session_state.show_answer_card_detail = True
        st.session_state.answer_card_clicked = None
        st.rerun()

    st.divider()

    # 显示答题统计
    correct_count = sum(1 for r in results if r['is_correct'])
    total_count = len(results)
    accuracy = (correct_count / total_count * 100) if total_count > 0 else 0

    col_stat1, col_stat2, col_stat3 = st.columns(3)
    with col_stat1:
        st.metric("总题数", total_count)
    with col_stat2:
        st.metric("正确数", correct_count)
    with col_stat3:
        st.metric("正确率", f"{accuracy:.1f}%")

    # 详细答题情况 - 添加查看详情按钮
    st.subheader("详细答题情况")

    for idx, result in enumerate(results):
        with st.container():
            col_status, col_content, col_action = st.columns([1, 3, 1])

            with col_status:
                if result['is_correct']:
                    st.success(f"第{idx + 1}题 ✅")
                else:
                    st.error(f"第{idx + 1}题 ❌")

            with col_content:
                st.write(f"**题目:** {result['question'][:100]}...")
                st.write(f"**你的答案:** {result['user']}")
                st.write(f"**正确答案:** {result['correct']}")
                st.write(f"**用时:** {result['time']}秒")

            with col_action:
                if st.button("查看详情", key=f"view_detail_{idx}"):
                    st.session_state.jump_to_question = idx
                    st.session_state.show_answer_card_detail = True
                    st.rerun()

            if idx < len(results) - 1:
                st.divider()


def add_enhanced_wheel_support():
    """增强的鼠标滚轮支持"""
    js_code = """
    <script>
    (function() {
        const setupEnhancedWheelSupport = () => {
            const doc = window.parent.document;
            let isProcessing = false;

            const handleWheel = (e) => {
                if (isProcessing) return;

                const input = e.target;
                if (input.type !== 'number') return;

                // 检查是否是我们的题目数量输入框
                const container = input.closest('[data-testid="stNumberInput"]');
                if (!container) return;

                // 确保是我们应用中的输入框
                if (!container.querySelector('input[data-testid*="stNumberInput"]')) {
                    return;
                }

                e.preventDefault();
                e.stopPropagation();

                isProcessing = true;

                const step = parseInt(input.step) || 1;
                const max = parseInt(input.max) || 100;
                const min = parseInt(input.min) || 1;
                const currentValue = parseInt(input.value) || min;

                // 确定方向
                const delta = Math.sign(e.deltaY) * -1; // 反转方向（向上滚增加）

                let newValue = currentValue + (delta * step);
                newValue = Math.max(min, Math.min(max, newValue));

                if (newValue !== currentValue) {
                    input.value = newValue;

                    // 触发变化事件
                    const event = new Event('change', { bubbles: true });
                    input.dispatchEvent(event);

                    // 视觉反馈
                    input.style.boxShadow = '0 0 0 2px #4CAF50';
                    setTimeout(() => {
                        input.style.boxShadow = '';
                    }, 200);
                }

                setTimeout(() => {
                    isProcessing = false;
                }, 50);
            };

            // 为所有数字输入框添加滚轮事件
            const inputs = doc.querySelectorAll('input[type="number"]');
            inputs.forEach(input => {
                // 移除旧的监听器
                input.removeEventListener('wheel', handleWheel);
                // 添加新的监听器
                input.addEventListener('wheel', handleWheel, { passive: false });
            });
        };

        // 延迟初始化，确保DOM已加载
        setTimeout(setupEnhancedWheelSupport, 1000);

        // 监听DOM变化，为新增的元素添加支持
        const observer = new MutationObserver(() => {
            setTimeout(setupEnhancedWheelSupport, 500);
        });

        const doc = window.parent.document;
        observer.observe(doc.body, { childList: true, subtree: true });
    })();
    </script>
    """
    components.html(js_code, height=0)


def render_keyboard_controls():
    """渲染键盘控制JS代码 - 幻影按钮方案"""
    # 只有在答题状态下且启用键盘控制才激活
    if not st.session_state.get('quiz_active', False) or not st.session_state.get('keyboard_control', False):
        return

    components.html(
        """
        <script>
        (function() {
            const doc = window.parent.document;
            let isProcessing = false;

            // 隐藏所有幻影按钮
            function hidePhantomButtons() {
                const buttons = doc.querySelectorAll('button');
                buttons.forEach(btn => {
                    if (btn.innerText && btn.innerText.includes(":::")) {
                        btn.style.position = 'fixed';
                        btn.style.opacity = '0';
                        btn.style.pointerEvents = 'none';
                        btn.style.zIndex = '-1';
                        btn.style.left = '0';
                        btn.style.top = '0';
                        btn.style.height = '1px';
                        btn.style.width = '1px';
                        btn.style.overflow = 'hidden';
                    }
                });
            }

            // 通过文本查找并点击按钮
            function clickByText(keyword) {
                try {
                    const buttons = Array.from(doc.querySelectorAll('button'));
                    const target = buttons.find(btn => 
                        btn.innerText && btn.innerText.includes(keyword)
                    );
                    if (target) {
                        target.click();
                        console.log('✅ 点击幻影按钮:', keyword);
                        return true;
                    }
                    console.log('❌ 未找到幻影按钮:', keyword);
                    return false;
                } catch (err) {
                    console.error('点击按钮失败:', err);
                    return false;
                }
            }

            // 按键处理函数
            const handleKeydown = (e) => {
                // 安全检查：如果焦点在输入框内，不触发快捷键
                const activeTag = doc.activeElement.tagName;
                if (['INPUT', 'TEXTAREA', 'SELECT'].includes(activeTag)) {
                    // 如果是文本输入，允许输入
                    if (doc.activeElement.type === 'text') {
                        return;
                    }
                }

                const key = e.key;

                // ================================================
                // 1. 数字键 1-6：选择选项
                // ================================================
                if (key >= '1' && key <= '6') {
                    e.preventDefault();
                    e.stopPropagation();

                    if (isProcessing) return;
                    isProcessing = true;

                    // 按键1对应索引0（选项A）
                    const index = parseInt(key) - 1;
                    clickByText(`:::OPT_${index}:::`);

                    // 视觉反馈
                    highlightOptionFeedback(index);

                    setTimeout(() => {
                        isProcessing = false;
                    }, 50);
                    return;
                }

                // ================================================
                // 2. Enter键：提交答案
                // ================================================
                if (key === 'Enter') {
                    e.preventDefault();
                    e.stopPropagation();

                    if (isProcessing) return;
                    isProcessing = true;

                    clickByText(":::NAV_ENTER:::");
                    highlightEnterFeedback();

                    setTimeout(() => {
                        isProcessing = false;
                    }, 100);
                    return;
                }

                // ================================================
                // 3. 方向键：切换题目
                // ================================================
                if (key === 'ArrowLeft' || key === 'ArrowRight') {
                    e.preventDefault();  // 阻止浏览器默认行为
                    e.stopPropagation();

                    if (isProcessing) return;
                    isProcessing = true;

                    const keyword = key === 'ArrowLeft' ? ":::NAV_PREV:::" : ":::NAV_NEXT:::";
                    clickByText(keyword);

                    // 视觉反馈
                    highlightArrowFeedback(key);

                    setTimeout(() => {
                        isProcessing = false;
                    }, 100);
                    return;
                }
            };

            // 视觉反馈函数
            function highlightOptionFeedback(index) {
                // 在主区域显示按键反馈
                const mainSection = doc.querySelector('section[data-testid="stMain"]');
                if (!mainSection) return;

                // 寻找对应的选项元素并高亮
                const radios = mainSection.querySelectorAll('div[data-testid="stRadio"] label');
                if (radios && index < radios.length) {
                    const label = radios[index];
                    const originalBg = label.style.backgroundColor;
                    label.style.backgroundColor = '#e3f2fd';
                    label.style.transition = 'background-color 0.3s';

                    setTimeout(() => {
                        label.style.backgroundColor = originalBg || '';
                    }, 300);
                }

                // 多选的高亮
                const checkboxes = mainSection.querySelectorAll('div[data-testid="stCheckbox"] label');
                if (checkboxes && index < checkboxes.length) {
                    const label = checkboxes[index];
                    const originalBg = label.style.backgroundColor;
                    label.style.backgroundColor = '#e3f2fd';
                    label.style.transition = 'background-color 0.3s';

                    setTimeout(() => {
                        label.style.backgroundColor = originalBg || '';
                    }, 300);
                }

                // 计时器附近显示按键提示
                showFloatingHint(`按键 ${index + 1}`);
            }

            function highlightEnterFeedback() {
                showFloatingHint('提交答案');

                // 找到提交按钮并高亮
                const buttons = Array.from(doc.querySelectorAll('button'));
                const submitBtn = buttons.find(btn => 
                    btn.innerText && (btn.innerText.includes('提交') || btn.innerText.includes('下一题'))
                );
                if (submitBtn) {
                    const originalBg = submitBtn.style.backgroundColor;
                    submitBtn.style.backgroundColor = '#4CAF50';
                    submitBtn.style.color = 'white';

                    setTimeout(() => {
                        submitBtn.style.backgroundColor = originalBg || '';
                        submitBtn.style.color = '';
                    }, 300);
                }
            }

            function highlightArrowFeedback(key) {
                const direction = key === 'ArrowLeft' ? '上一题' : '下一题';
                showFloatingHint(direction);
            }

            function showFloatingHint(text) {
                // 移除现有的提示
                const existingHint = doc.getElementById('keyboard-feedback-hint');
                if (existingHint) {
                    existingHint.remove();
                }

                // 创建新的提示
                const hint = doc.createElement('div');
                hint.id = 'keyboard-feedback-hint';
                hint.innerHTML = `
                    <div style="
                        position: fixed;
                        top: 100px;
                        right: 30px;
                        background: rgba(76, 175, 80, 0.9);
                        color: white;
                        padding: 10px 20px;
                        border-radius: 20px;
                        font-size: 14px;
                        font-weight: bold;
                        z-index: 99999;
                        box-shadow: 0 4px 12px rgba(0,0,0,0.2);
                        backdrop-filter: blur(5px);
                        animation: fadeInOut 1s ease-in-out;
                        border: 1px solid rgba(255,255,255,0.2);
                    ">
                        🎮 ${text}
                    </div>
                `;

                // 添加动画样式
                const style = doc.createElement('style');
                style.textContent = `
                    @keyframes fadeInOut {
                        0% { opacity: 0; transform: translateY(-20px); }
                        20% { opacity: 1; transform: translateY(0); }
                        80% { opacity: 1; transform: translateY(0); }
                        100% { opacity: 0; transform: translateY(-20px); }
                    }
                `;

                doc.head.appendChild(style);
                doc.body.appendChild(hint);

                // 1秒后自动移除
                setTimeout(() => {
                    if (hint.parentNode) {
                        hint.parentNode.removeChild(hint);
                    }
                }, 1000);
            }

            // 初始化
            function initKeyboard() {
                try {
                    // 移除旧监听器
                    doc.removeEventListener('keydown', handleKeydown);
                    // 添加新监听器（使用捕获阶段）
                    doc.addEventListener('keydown', handleKeydown, { capture: true });

                    // 隐藏幻影按钮
                    hidePhantomButtons();

                    // 使用MutationObserver保持监听器存活并隐藏幻影按钮
                    if (!window.phantomObserver) {
                        window.phantomObserver = new MutationObserver(() => {
                            hidePhantomButtons();
                        });
                        window.phantomObserver.observe(doc.body, {
                            childList: true,
                            subtree: true,
                            attributes: true
                        });
                    }

                    console.log('✅ 幻影按钮键盘控制已初始化');
                } catch (err) {
                    console.error('键盘控制初始化失败:', err);
                }
            }

            // 延迟初始化
            setTimeout(() => {
                initKeyboard();
            }, 1000);

            // 清理函数
            window.__cleanupPhantomKeyboard = function() {
                if (window.phantomObserver) {
                    window.phantomObserver.disconnect();
                    window.phantomObserver = null;
                }
                doc.removeEventListener('keydown', handleKeydown);
                console.log('🔄 幻影按钮键盘控制已清理');
            };

        })();
        </script>
        """,
        height=0,
    )


def cleanup_keyboard_controls():
    """清理键盘控制 - 更新版"""
    components.html(
        """
        <script>
        if (window.__cleanupPhantomKeyboard) {
            window.__cleanupPhantomKeyboard();
        }
        // 也清理旧的监听器
        const doc = window.parent.document;
        doc.removeEventListener('keydown', handleKeydown);
        console.log('🔄 所有键盘控制已清理');
        </script>
        """,
        height=0
    )


def render_dashboard():
    """渲染仪表盘"""
    st.header("🏠 智能刷题系统 Pro v3.5")

    col1, col2, col3 = st.columns([2, 1, 1])

    with col1:
        st.markdown("""
        ### 🚀 主要功能

        **1. 📚 题库管理**
        - 导入Excel/CSV题库文件
        - 智能列名自动匹配
        - 题库库管理，避免重复导入
        - 多题库切换和管理

        **2. 📖 刷题模式**
        - 顺序刷题：按顺序练习所有题目
        - 随机刷题：随机抽取题目练习
        - 错题重练：专门练习答错的题目

        **3. 🎯 学习辅助**
        - 计时功能：每题限时，提高效率
        - 学习统计：记录学习进度和正确率
        - 智能错题本：记录错误次数，按错误次数排序
        - 学习进度管理：保存和继续上次刷题进度
        - 答题卡功能：查看答题情况，快速跳转

        **4. ⚡ 特色功能**
        - 选项随机打乱：防止记忆答案
        - 数据导出：导出错题本和学习报告
        - 学习分析：可视化学习进度
        - 智能题型识别：自动识别单选题、多选题、判断题、填空题
        - 鼠标滚轮调整：方便调整题目数量
        - 键盘控制：支持键盘快速答题
        - 错题本筛选清空：按条件清空错题
        """)

    with col2:
        st.markdown("### 📊 系统状态")

        if st.session_state.current_bank_name:
            bank_name = st.session_state.current_bank_name
            display_name = truncate_filename(bank_name, 15)
            st.metric("当前题库", display_name)
            if st.session_state.data is not None:
                st.caption(f"{len(st.session_state.data)}题")
        elif st.session_state.data is not None:
            df = st.session_state.data
            st.metric("题库题数", len(df))
            if '题型' in df.columns:
                st.metric("题型种类", df['题型'].nunique())
        else:
            st.info("尚未加载题库")

        banks = get_all_question_banks()
        if banks:
            st.metric("题库数量", len(banks))

    with col3:
        st.markdown("### 📈 学习记录")

        try:
            history_df = get_study_history(1)
            if not history_df.empty:
                today_stats = history_df.iloc[0]
                st.metric("今日刷题", today_stats['total_questions'])
                st.metric("今日正确率", f"{today_stats['accuracy']:.1f}%")
            else:
                st.info("今日尚未学习")
                st.metric("今日刷题", 0)
                st.metric("今日正确率", "0.0%")
        except Exception as e:
            st.metric("今日刷题", 0)
            st.metric("今日正确率", "0.0%")
            st.caption("数据加载中...")

        try:
            wrong_list = get_wrong_questions(limit=10)
            if wrong_list:
                total_errors = sum(q.get('_error_count', 1) for q in wrong_list)
                st.metric("错题数量", f"{len(wrong_list)}道")
                if len(wrong_list) > 0:
                    avg_errors = total_errors / len(wrong_list)
                    st.caption(f"平均错误次数: {avg_errors:.1f}次/题")
        except Exception as e:
            st.metric("错题数量", "0道")
            st.caption("数据加载中...")

    st.divider()
    st.subheader("⚡ 快速开始")

    quick_col1, quick_col2, quick_col3, quick_col4 = st.columns(4)

    with quick_col1:
        if st.button("📂 导入题库", use_container_width=True, help="导入新的题库文件"):
            st.session_state.current_page = 'import'
            st.rerun()

    with quick_col2:
        if st.session_state.data is not None:
            if st.button("📚 开始刷题", use_container_width=True, help="选择模式开始刷题"):
                st.session_state.current_page = 'practice'
                st.rerun()
        else:
            st.button("📚 开始刷题", use_container_width=True, disabled=True, help="请先导入题库")

    with quick_col3:
        if st.button("📚 题库管理", use_container_width=True, help="管理已导入的题库"):
            st.session_state.current_page = 'banks'
            st.rerun()

    with quick_col4:
        if st.button("📕 查看错题本", use_container_width=True, help="查看和管理错题"):
            st.session_state.current_page = 'wrong_book'
            st.rerun()

    st.divider()
    st.subheader("📋 下载标准模板")

    st.markdown("""
    **💡 提示：** 如果您有PDF题库，可以使用AI工具（如ChatGPT、文心一言等）将PDF内容转换为标准格式。
    """)

    template_df = create_template_download()

    st.markdown("**综合题库模板（包含题号和题型列，4种题型示例）**")

    st.markdown("""
    <div style="
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        border-radius: 10px;
        padding: 15px;
        text-align: center;
        margin: 10px 0;
        box-shadow: 0 4px 6px rgba(0,0,0,0.1);
    ">
        <a href="data:file/csv;base64,{}" download="综合题库模板.csv" 
           style="
                color: white;
                text-decoration: none;
                font-size: 16px;
                font-weight: bold;
                display: block;
                padding: 8px;
           ">
            📥 下载综合题库模板（包含题号和题型列，4种题型示例）
        </a>
    </div>
    """.format(base64.b64encode(template_df.to_csv(index=False, encoding='utf-8-sig').encode()).decode()),
                unsafe_allow_html=True)

    with st.expander("📄 查看模板内容"):
        st.markdown("**模板包含以下示例题目：**")
        preview_df = template_df.copy()

        preview_cols = ['题号', '题型', '题目', '答案']
        if '解析' in preview_df.columns:
            preview_cols.append('解析')

        st.dataframe(preview_df[preview_cols], use_container_width=True)
        st.caption("模板包含题号、题型列，以及单选题、多选题、判断题、填空题各1道示例题")

    st.divider()
    st.subheader("📖 使用指南")

    guide_col1, guide_col2, guide_col3 = st.columns(3)

    with guide_col1:
        st.markdown("""
        **第一步：准备题库**
        1. 下载标准模板
        2. 整理题库到模板格式
        3. 保存为Excel或CSV文件

        **💡 AI转换提示：**
        ```
        请将以下PDF内容转换为题库：
        - 题号：[题目编号]
        - 题型：[题型：单选题/多选题/判断题/填空题]
        - 题目：[题目内容]
        - 答案：[正确答案]
        - 选项：[选项列表]
        - 解析：[答案解析]
        ```
        """)

    with guide_col2:
        st.markdown("""
        **第二步：导入题库**
        1. 点击"导入题库"
        2. 上传准备好的文件
        3. 配置列名映射
        4. 确认导入并保存到题库库

        **💡 导入技巧：**
        - 系统会自动匹配列名
        - 可手动调整映射关系
        - 支持多种文件编码
        - 题库会自动保存，避免重复导入
        """)

    with guide_col3:
        st.markdown("""
        **第三步：学习提升**
        1. 选择刷题模式
        2. 设置练习参数
        3. 开始答题练习
        4. 查看错题统计
        5. 使用答题卡复盘

        **💡 学习建议：**
        - 每天坚持练习20-30题
        - 重点关注错题本中的高频错题
        - 定期查看学习统计
        - 利用题库管理切换不同练习内容
        - 使用学习进度管理继续未完成的练习
        - 启用键盘控制提高答题效率
        """)


# --- 新增功能函数 ---
def truncate_filename(filename, max_length=25):
    """截断长文件名，用于显示 - 新增功能"""
    if not filename:
        return "未命名"

    if len(filename) <= max_length:
        return filename

    name_parts = filename.split('.')
    if len(name_parts) > 1:
        name = '.'.join(name_parts[:-1])
        ext = name_parts[-1]
        if len(name) > max_length - 5:
            return name[:max_length - 8] + '...' + name[-5:] + '.' + ext
        else:
            return filename
    else:
        return filename[:max_length - 3] + '...'


def add_wheel_support(input_key):
    """添加鼠标滚轮支持到数字输入框"""
    js_code = f"""
    <script>
    (function() {{
        var input = document.querySelector('input[data-testid="stNumberInput-{input_key}"] input');
        if (input) {{
            input.addEventListener('wheel', function(e) {{
                e.preventDefault();
                var step = parseInt(this.step) || 1;
                var max = parseInt(this.max) || 100;
                var min = parseInt(this.min) || 1;
                var value = parseInt(this.value) || min;

                if (e.deltaY < 0) {{
                    // 向上滚动，增加
                    this.value = Math.min(max, value + step);
                }} else {{
                    // 向下滚动，减少
                    this.value = Math.max(min, value - step);
                }}

                // 触发变化事件
                var event = new Event('change', {{ bubbles: true }});
                this.dispatchEvent(event);
            }}, {{ passive: false }});
        }}
    }})();
    </script>
    """
    components.html(js_code, height=0)


# --- 主程序 ---
init_session_state()

# 应用CSS样式 - 使用亮色方案配色
st.markdown(f"""
    <style>
    .main-header {{
        padding: 1rem 0;
        border-bottom: 2px solid #4CAF50;
        margin-bottom: 2rem;
    }}
    .question-card {{
        background: white;
        padding: 1.5rem;
        border-radius: 10px;
        box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        margin-bottom: 1.5rem;
    }}
    .correct-answer {{
        color: #4CAF50;
        font-weight: bold;
    }}
    .wrong-answer {{
        color: #f44336;
        font-weight: bold;
    }}
    .stButton > button {{
        transition: all 0.3s ease;
    }}
    .stButton > button:hover {{
        transform: translateY(-2px);
        box-shadow: 0 4px 8px rgba(0,0,0,0.2);
    }}
    .filename-truncate {{
        max-width: 150px;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
    }}
    .template-download {{
        background: #f8f9fa;
        border: 1px solid #dee2e6;
        border-radius: 8px;
        padding: 12px;
        margin-bottom: 10px;
        text-align: center;
    }}
    .template-download:hover {{
        background: #e9ecef;
        border-color: #adb5bd;
    }}
    /* 选项列设置按钮美化 */
    .option-btn-container {{
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 10px;
        margin: 10px 0;
    }}
    .option-btn {{
        min-width: 50px;
        height: 50px;
        font-size: 20px;
        font-weight: bold;
        border-radius: 8px;
        border: 2px solid #4CAF50;
        background: white;
        color: #4CAF50;
        cursor: pointer;
        transition: all 0.3s ease;
    }}
    .option-btn:hover {{
        background: #4CAF50;
        color: white;
        transform: scale(1.05);
    }}
    .option-btn:disabled {{
        background: #e0e0e0;
        border-color: #9e9e9e;
        color: #9e9e9e;
        cursor: not-allowed;
        transform: none;
    }}
    .option-count-display {{
        font-size: 24px;
        font-weight: bold;
        color: #4CAF50;
        padding: 8px 16px;
        background: linear-gradient(135deg, #e8f5e9 0%, #c8e6c9 100%);
        border-radius: 8px;
        border: 2px solid #4CAF50;
        min-width: 60px;
        text-align: center;
    }}
    /* 映射设置美化 */
    .mapping-info-box {{
        background: #f8f9fa;
        border-radius: 10px;
        padding: 15px;
        margin: 10px 0;
        border: 1px solid #d1d9e6;
        color: #333333;
    }}
    /* 测试映射结果表格 */
    .test-result-table {{
        width: 100% !important;
    }}
    /* 错题次数标记 */
    .error-count-badge {{
        display: inline-block;
        background: #ff5722;
        color: white;
        border-radius: 12px;
        padding: 2px 8px;
        font-size: 12px;
        margin-left: 5px;
        font-weight: bold;
    }}
    /* 亮色模式配色 */
    .light-info-box {{
        background: #f8f9fa;
        border-radius: 10px;
        padding: 15px;
        margin: 10px 0;
        border-left: 4px solid #4CAF50;
        color: #333333;
    }}
    .light-warning-box {{
        background: #fff3cd;
        border-radius: 10px;
        padding: 15px;
        margin: 10px 0;
        border-left: 4px solid #ffc107;
        color: #856404;
    }}

    /* 修复表格宽度问题 */
    .stDataFrame {{
        width: 100% !important;
        max-width: 100% !important;
    }}
    div[data-testid="stDataFrame"] {{
        width: 100% !important;
    }}
    div[data-testid="stDataFrameResizable"] {{
        width: 100% !important;
    }}

    /* 答题卡样式 */
    .answer-card-item {{
        width: 40px;
        height: 40px;
        display: flex;
        align-items: center;
        justify-content: center;
        border-radius: 5px;
        margin: 2px;
        cursor: pointer;
        transition: all 0.3s ease;
    }}
    .answer-card-item:hover {{
        transform: scale(1.1);
    }}
    .answer-card-correct {{
        background: #4CAF50;
        color: white;
    }}
    .answer-card-wrong {{
        background: #f44336;
        color: white;
    }}

    /* 禁用图表缩放 */
    .js-plotly-plot .plotly .modebar {{
        display: none !important;
    }}

    /* 数字输入框滚轮支持 */
    input[type="number"] {{
        cursor: ns-resize;
    }}

    /* 键盘控制提示 */
    .keyboard-hint {{
        background: #e3f2fd;
        border: 1px solid #2196f3;
        border-radius: 5px;
        padding: 8px 12px;
        margin: 10px 0;
        font-size: 14px;
        color: #1565c0;
    }}

    /* 键盘控制视觉反馈 */
    .keyboard-selected {{
        background-color: #e3f2fd !important;
        border-color: #2196f3 !important;
        box-shadow: 0 0 0 2px rgba(33, 150, 243, 0.3);
        transition: all 0.2s ease;
    }}

    /* 键盘快捷键提示 */
    .keyboard-shortcut {{
        display: inline-block;
        background: #f0f0f0;
        border: 1px solid #ddd;
        border-radius: 4px;
        padding: 2px 6px;
        margin: 0 4px;
        font-size: 12px;
        font-family: monospace;
        color: #333;
    }}

    /* 测试映射表格优化 */
    .test-mapping-result {{
        width: 100% !important;
        margin-top: 20px;
    }}

    /* 确保所有表格都能横向扩展 */
    .stDataFrame > div {{
        width: 100% !important;
    }}

    /* 修复测试映射表格容器 */
    div[data-testid="stExpander"] div[data-testid="stVerticalBlock"] {{
        width: 100% !important;
    }}

    /* 键盘控制浮动提示 */
    .keyboard-float-hint {{
        position: fixed;
        bottom: 20px;
        right: 20px;
        background: rgba(0, 0, 0, 0.8);
        color: white;
        padding: 10px 15px;
        border-radius: 10px;
        font-size: 14px;
        z-index: 9999;
        max-width: 300px;
        box-shadow: 0 4px 12px rgba(0,0,0,0.2);
        backdrop-filter: blur(5px);
        border: 1px solid rgba(255,255,255,0.1);
    }}
    </style>
""", unsafe_allow_html=True)

# 侧边栏导航
with st.sidebar:
    st.markdown("## 🎯 功能导航")

    st.divider()

    # 导航选项
    page_options = {
        'dashboard': '🏠 仪表盘',
        'import': '📂 导入题库',
        'banks': '📚 题库管理',
        'practice': '📖 开始刷题',
        'progress': '📋 学习进度',
        'wrong_book': '📕 错题本',
        'stats': '📈 学习统计'
    }

    # 当前页面选择
    current_page = st.radio(
        "选择功能",
        options=list(page_options.keys()),
        format_func=lambda x: page_options[x],
        index=list(page_options.keys()).index(st.session_state.current_page)
    )

    if current_page != st.session_state.current_page:
        if st.session_state.quiz_active and st.session_state.quiz_completed:
            # 保存进度
            if st.session_state.current_bank_id and st.session_state.practice_mode:
                save_study_progress(
                    bank_id=st.session_state.current_bank_id,
                    practice_mode=st.session_state.practice_mode,
                    current_index=st.session_state.current_index,
                    question_results=st.session_state.question_results,
                    total_questions=len(st.session_state.data) if st.session_state.random_mode else len(
                        st.session_state.random_indices) if st.session_state.random_indices else len(
                        st.session_state.data),
                    is_completed=st.session_state.quiz_completed
                )

            st.session_state.quiz_active = False
            st.session_state.quiz_completed = False
            st.session_state.force_exit_results = True
            if 'final_quiz_time' in st.session_state:
                del st.session_state.final_quiz_time

        st.session_state.current_page = current_page
        st.rerun()

    st.divider()

    # 系统状态
    st.markdown("### 📊 系统状态")

    # 题库信息
    if st.session_state.current_bank_name:
        bank_name = st.session_state.current_bank_name
        display_name = truncate_filename(bank_name, 15)
        st.metric("当前题库", display_name)
        if st.session_state.data is not None:
            st.caption(f"{len(st.session_state.data)}题")

    # 题库数量
    banks = get_all_question_banks()
    if banks:
        st.caption(f"共{len(banks)}个题库")

    # 学习进度
    progress_list = get_all_study_progress()
    if progress_list:
        st.metric("未完成进度", f"{len(progress_list)}个")

    st.divider()

    # 快捷操作
    st.markdown("### ⚡ 快捷操作")

    if st.button("🔄 刷新页面", use_container_width=True):
        st.rerun()

    if st.session_state.quiz_active and not st.session_state.quiz_completed:
        if st.button("🏠 退出刷题", use_container_width=True, type="secondary"):
            # 保存进度
            if st.session_state.current_bank_id and st.session_state.practice_mode:
                save_study_progress(
                    bank_id=st.session_state.current_bank_id,
                    practice_mode=st.session_state.practice_mode,
                    current_index=st.session_state.current_index,
                    question_results=st.session_state.question_results,
                    total_questions=len(st.session_state.data) if st.session_state.random_mode else len(
                        st.session_state.random_indices) if st.session_state.random_indices else len(
                        st.session_state.data)
                )
                st.success("进度已自动保存")

            st.session_state.quiz_active = False
            st.session_state.sidebar_collapsed = False
            st.rerun()

# --- 主界面显示 ---

# 刷题模式
if st.session_state.quiz_active and not st.session_state.force_exit_results:
    # 渲染键盘控制
    if st.session_state.keyboard_control:
        render_keyboard_controls()
        # 添加键盘控制提示
        st.markdown("""
        <div class="keyboard-float-hint">
            <div style="font-weight: bold; margin-bottom: 5px;">🎮 键盘控制已启用</div>
            <div style="font-size: 12px; opacity: 0.9;">
                <div>数字键1-6: 选择选项</div>
                <div>Enter: 提交答案</div>
                <div>← →: 切换题目</div>
            </div>
        </div>
        """, unsafe_allow_html=True)

    # 结果结算页
    # 在结果结算页面的答题卡显示逻辑部分
    if st.session_state.quiz_completed:
        results = st.session_state.question_results

        if results:
            # 关键修复：只在完成答题时显示气球，答题卡操作不显示
            # 检查是否已经显示过庆祝特效
            if not st.session_state.get('celebration_shown', False):
                st.balloons()
                st.session_state.celebration_shown = True

            st.header("🎉 测验完成！")

            # 显示答题卡
            if st.button("📋 查看答题卡", type="primary"):
                st.session_state.show_answer_card = True

            if st.session_state.show_answer_card:
                render_answer_card()
                st.divider()

            correct_count = sum(1 for r in results if r['is_correct'])
            total_count = len(results)
            score = int(correct_count / total_count * 100) if total_count > 0 else 0

            if 'final_quiz_time' not in st.session_state or st.session_state.final_quiz_time is None:
                if st.session_state.quiz_start_time:
                    st.session_state.final_quiz_time = time.time() - st.session_state.quiz_start_time
                else:
                    st.session_state.final_quiz_time = 0

            total_time = st.session_state.final_quiz_time
            # 使用统一的时间计算方法
            save_study_stats_with_consistent_time(total_count, correct_count)

            # 标记进度为已完成
            if st.session_state.current_bank_id and st.session_state.practice_mode:
                save_study_progress(
                    bank_id=st.session_state.current_bank_id,
                    practice_mode=st.session_state.practice_mode,
                    current_index=st.session_state.current_index,
                    question_results=st.session_state.question_results,
                    total_questions=len(st.session_state.data) if st.session_state.random_mode else len(
                        st.session_state.random_indices) if st.session_state.random_indices else len(
                        st.session_state.data),
                    is_completed=True
                )

            # 正确代码 - 显示本次测验的数据，不是历史统计
            if st.session_state.question_results:
                results = st.session_state.question_results
                correct_count = sum(1 for r in results if r['is_correct'])
                total_count = len(results)

                # 计算本次测验的总耗时
                if 'final_quiz_time' in st.session_state and st.session_state.final_quiz_time is not None:
                    total_time = st.session_state.final_quiz_time
                elif st.session_state.quiz_start_time:
                    total_time = time.time() - st.session_state.quiz_start_time
                else:
                    total_time = 0

                # 计算平均正确率
                score = int(correct_count / total_count * 100) if total_count > 0 else 0

                # 使用时间格式化函数
                formatted_time = format_time(total_time)

                col1, col2, col3, col4 = st.columns(4)
                col1.metric("总题数", total_count)
                col2.metric("正确数", correct_count)
                col3.metric("正确率", f"{score}%")
                col4.metric("总耗时", formatted_time)
            else:
                # 没有答题记录的情况
                col1, col2, col3, col4 = st.columns(4)
                col1.metric("总题数", 0)
                col2.metric("正确数", 0)
                col3.metric("正确率", "0%")
                col4.metric("总耗时", "0秒")

            with st.expander("📋 详细报告", expanded=True):
                report_df = pd.DataFrame(results)
                report_df['状态'] = report_df['is_correct'].apply(lambda x: '✅ 正确' if x else '❌ 错误')
                st.dataframe(
                    report_df[['index', 'question', 'user', 'correct', '状态', 'time']],
                    use_container_width=True,
                    column_config={
                        'index': '题号',
                        'question': '题目',
                        'user': '你的答案',
                        'correct': '正确答案',
                        '状态': '状态',
                        'time': '用时(秒)'
                    }
                )

            wrong_results = [r for r in results if not r['is_correct']]
            if wrong_results:
                st.subheader("📝 错题分析")
                for r in wrong_results:
                    st.error(f"第{r['index'] + 1}题: {r['question'][:50]}...")
        else:
            st.header("📝 测验已结束")
            st.info("您没有回答任何题目")
            if 'final_quiz_time' not in st.session_state or st.session_state.final_quiz_time is None:
                if st.session_state.quiz_start_time:
                    st.session_state.final_quiz_time = time.time() - st.session_state.quiz_start_time
                else:
                    st.session_state.final_quiz_time = 0

            total_time = st.session_state.final_quiz_time
            # 使用新的格式化函数
            formatted_time = format_time(total_time)
            col4.metric("总耗时", formatted_time)

        col_back, col_retry, col_export = st.columns(3)
        with col_back:
            if st.button("🏠 返回主页", use_container_width=True):
                st.session_state.quiz_active = False
                st.session_state.sidebar_collapsed = False
                st.session_state.force_exit_results = False
                st.session_state.show_answer_card = False
                st.session_state.celebration_shown = False  # 重置庆祝状态
                if 'final_quiz_time' in st.session_state:
                    del st.session_state.final_quiz_time
                st.rerun()

        with col_retry:
            if st.button("🔄 重新练习", use_container_width=True):
                st.session_state.force_exit_results = False
                st.session_state.show_answer_card = False
                st.session_state.celebration_shown = False  # 重置庆祝状态
                if 'final_quiz_time' in st.session_state:
                    del st.session_state.final_quiz_time
                start_quiz('random' if st.session_state.random_mode else 'sequential')
                st.rerun()

        with col_export:
            if results:
                if st.button("📥 导出报告", use_container_width=True):
                    report_df = pd.DataFrame(results)
                    csv = report_df.to_csv(index=False, encoding='utf-8-sig')
                    st.download_button(
                        "下载CSV",
                        csv,
                        f"测验报告_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                        "text/csv"
                    )
    # 答题页
    else:
        df = st.session_state.data


        # 获取当前题目和总题数的统一函数
        def get_current_question_and_total():
            """统一获取当前题目和总题数"""
            if st.session_state.random_mode:
                if not hasattr(st.session_state, 'random_indices') or st.session_state.current_index >= len(
                        st.session_state.random_indices):
                    return None, 0

                curr_idx = st.session_state.random_indices[st.session_state.current_index]
                row = df.loc[curr_idx]
                total_q = len(st.session_state.random_indices)
                # print(f"DEBUG: 随机模式 - 当前索引: {st.session_state.current_index}, 总题数: {total_q}")

            elif st.session_state.review_mode:
                if st.session_state.current_index >= len(df):
                    return None, 0

                row = df.iloc[st.session_state.current_index]
                total_q = len(df)

            else:
                # 顺序刷题模式 - 使用索引队列
                if hasattr(st.session_state, 'quiz_queue_indices') and st.session_state.quiz_queue_indices:
                    # 确保当前索引在范围内
                    if st.session_state.current_index >= len(st.session_state.quiz_queue_indices):
                        # 索引越界，调整到最后
                        st.session_state.current_index = len(st.session_state.quiz_queue_indices) - 1

                    original_idx = st.session_state.quiz_queue_indices[st.session_state.current_index]
                    row = df.loc[original_idx]
                    total_q = len(st.session_state.quiz_queue_indices)
                    print(
                        f"DEBUG: 顺序模式 - 队列索引: {st.session_state.current_index}, 原始索引: {original_idx}, 总题数: {total_q}")
                else:
                    # 回退逻辑
                    if st.session_state.current_index >= len(df):
                        return None, 0

                    row = df.iloc[st.session_state.current_index]
                    total_q = len(df)
                    print(f"WARNING: 顺序模式未找到索引队列，使用原始数据")

            return row, total_q


        # 使用统一函数获取题目
        row, total_q = get_current_question_and_total()

        if row is None:
            st.error("无法获取题目数据")
            st.rerun()

        is_timeout_check = check_timeout_logic()
        if is_timeout_check and not st.session_state.show_result:
            submit_answer_action(row)
            st.rerun()

        with st.container():
            st.markdown('<div class="question-card">', unsafe_allow_html=True)

            col_info1, col_info2, col_timer = st.columns([6, 2, 2])
            with col_info1:
                # 统一显示逻辑（解决第7个问题）
                if '题号' in row and str(row['题号']).strip():
                    original_number = row['题号']
                    if isinstance(original_number, (int, float)):
                        display_number = f"Q{int(original_number)}"
                    else:
                        display_number = f"Q{original_number}" if not str(original_number).startswith('Q') else str(original_number)
                    st.markdown(f"### {display_number}")
                else:
                    st.markdown(f"### Q{st.session_state.current_index + 1}")
                st.markdown(f"**{row['题目']}**")

            with col_info2:
                st.metric("进度", f"{st.session_state.current_index + 1}/{total_q}")
                st.caption(f"题型: {row['题型']}")

            with col_timer:
                if not st.session_state.show_result:
                    render_js_timer()

            # 在答题界面的适当位置（大约在2600行），添加键盘控制提示：
            if st.session_state.keyboard_control and not st.session_state.show_result:
                # 在答题界面的适当位置，添加以下CSS和HTML代码
                st.markdown("""
                <style>
                /* 键盘控制提示框 - 紧凑版（解决第4个问题） */
                .keyboard-hint-compact {
                    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                    color: white;
                    border-radius: 8px;
                    padding: 10px 15px;
                    margin: 0 0 15px 0;
                    text-align: center;
                    box-shadow: 0 2px 8px rgba(0,0,0,0.15);
                    border: 1px solid rgba(255,255,255,0.2);
                    font-size: 13px;
                }
                .keyboard-hint-header {
                    font-size: 14px;
                    font-weight: bold;
                    margin-bottom: 5px;
                    display: flex;
                    align-items: center;
                    justify-content: center;
                    gap: 8px;
                }
                .keyboard-hint-keys {
                    display: flex;
                    justify-content: center;
                    gap: 15px;
                    flex-wrap: wrap;
                }
                .keyboard-key-item {
                    display: flex;
                    align-items: center;
                    gap: 4px;
                }
                .keyboard-key-badge {
                    background: rgba(255,255,255,0.2);
                    border: 1px solid rgba(255,255,255,0.3);
                    border-radius: 4px;
                    padding: 1px 6px;
                    font-size: 11px;
                    font-family: 'Monaco', 'Menlo', monospace;
                    color: white;
                    min-width: 40px;
                    text-align: center;
                }
                .keyboard-key-label {
                    font-size: 11px;
                    opacity: 0.9;
                }
                </style>
                """, unsafe_allow_html=True)

                # 然后在上方添加提示（放在题目容器之前）
                if st.session_state.keyboard_control and st.session_state.quiz_active:
                    st.markdown("""
                    <div class="keyboard-hint-compact">
                        <div class="keyboard-hint-header">
                            <span>🎮 键盘控制已启用</span>
                        </div>
                        <div class="keyboard-hint-keys">
                            <div class="keyboard-key-item">
                                <span class="keyboard-key-badge">1-6</span>
                                <span class="keyboard-key-label">选择选项</span>
                            </div>
                            <div class="keyboard-key-item">
                                <span class="keyboard-key-badge">Enter</span>
                                <span class="keyboard-key-label">提交答案</span>
                            </div>
                            <div class="keyboard-key-item">
                                <span class="keyboard-key-badge">← →</span>
                                <span class="keyboard-key-label">切换题目</span>
                            </div>
                        </div>
                    </div>
                    """, unsafe_allow_html=True)

            st.divider()

            user_choice = None
            disabled = st.session_state.show_result or st.session_state.auto_timeout

            q_type = row.get('题型', '单选题')

            if q_type in ['单选题', '判断题']:
                opts = []
                option_values = []

                if q_type == '判断题':
                    opts = ['A. 正确', 'B. 错误']
                    option_values = ['A', 'B']
                else:
                    for i in range(st.session_state.option_columns_count):
                        val = row.get(f'选项{chr(65 + i)}', '').strip()
                        if val:
                            opts.append(f"{chr(65 + i)}. {val}")
                            option_values.append(chr(65 + i))

                if st.session_state.shuffle_mode and q_type == '单选题':
                    combined = list(zip(opts, option_values))
                    random.shuffle(combined)
                    opts, option_values = zip(*combined) if combined else ([], [])

                val = st.radio("请选择答案:",
                               opts,
                               key=f"q_{st.session_state.current_index}",
                               disabled=disabled,
                               index=None)

                if val:
                    idx = opts.index(val)
                    user_choice = option_values[idx]

            elif q_type == '多选题':
                st.write("**多选题 (可多选):**")
                choices = []
                options = []

                for i in range(st.session_state.option_columns_count):
                    val = row.get(f'选项{chr(65 + i)}', '').strip()
                    if val:
                        options.append((chr(65 + i), val))

                if st.session_state.shuffle_mode:
                    random.shuffle(options)

                for opt_key, opt_val in options:
                    if st.checkbox(f"{opt_key}. {opt_val}",
                                   key=f"mq_{opt_key}_{st.session_state.current_index}",
                                   disabled=disabled):
                        choices.append(opt_key)

                if choices:
                    user_choice = "".join(sorted(choices))

            elif q_type == '填空题':
                user_choice = st.text_input("请输入答案:",
                                            key=f"t_{st.session_state.current_index}",
                                            disabled=disabled,
                                            placeholder="在此输入答案")

            st.markdown("</div>", unsafe_allow_html=True)
            # 原代码大约在2500-2550行，在答题卡器的question-card部分之后
            # 找到操作按钮部分，在操作按钮之前添加幻影按钮：

            # 在以下位置添加（在col_btn1, col_btn2, col_btn3之前）：

            # === 新增：幻影按钮区域 ===
            if st.session_state.get('keyboard_control', False) and st.session_state.get('quiz_active', False):
                with st.container():
                    # 创建幻影按钮（不可见但可点击）
                    # 选项按钮（最多6个）
                    for i in range(6):
                        st.button(
                            f":::OPT_{i}:::",
                            key=f"phantom_opt_{i}_{st.session_state.current_index}",
                            on_click=phantom_option_callback,
                            args=(i,),
                            help=f"键盘按键{i + 1}",
                            disabled=st.session_state.get('show_result', False),  # 解析界面禁用
                        )

                    # 导航按钮
                    st.button(
                        ":::NAV_PREV:::",
                        key=f"phantom_prev_{st.session_state.current_index}",
                        on_click=phantom_prev_callback,
                        disabled=not st.session_state.get('show_result', False),  # 只有解析界面可用
                    )

                    st.button(
                        ":::NAV_NEXT:::",
                        key=f"phantom_next_{st.session_state.current_index}",
                        on_click=phantom_next_callback,
                        disabled=not st.session_state.get('show_result', False),  # 只有解析界面可用
                    )

                    # 提交按钮
                    st.button(
                        ":::NAV_ENTER:::",
                        key=f"phantom_enter_{st.session_state.current_index}",
                        on_click=phantom_enter_callback,
                        disabled=st.session_state.get('show_result', False),  # 解析界面禁用
                    )
            # === 幻影按钮区域结束 ===

            # 隐藏幻影按钮的CSS
            st.markdown("""
            <style>
            /* 隐藏幻影按钮，但保持可点击 */
            button[kind="secondaryFormSubmit"]:has-text(":::") {
                display: none !important;
                visibility: hidden !important;
                opacity: 0 !important;
                position: absolute !important;
                left: -9999px !important;
                width: 1px !important;
                height: 1px !important;
                overflow: hidden !important;
                pointer-events: none !important;
            }
            </style>
            """, unsafe_allow_html=True)

            # 然后继续原有的操作按钮部分
            col_btn1, col_btn2, col_btn3 = st.columns([2, 1, 1])

            if not st.session_state.show_result:
                with col_btn1:
                    if st.button("✅ 提交答案", type="primary", use_container_width=True):
                        st.session_state.user_answer = user_choice
                        submit_answer_action(row)
                        st.rerun()

                with col_btn2:
                    if st.button("⏭️ 跳过本题", type="secondary", use_container_width=True):
                        if st.session_state.current_index < total_q - 1:
                            st.session_state.current_index += 1
                            start_question_timer()
                            st.rerun()

                with col_btn3:
                    if st.button("🏁 提前结束", type="secondary", key="early_exit_btn",use_container_width=True):
                        st.session_state.show_exit_confirm = True

                    # 添加确认对话框逻辑
                    if st.session_state.get('show_exit_confirm', False):
                        st.warning("⚠️ 确认提前结束答题吗？")

                        col_confirm1, col_confirm2, col_confirm3 = st.columns(3)

                        with col_confirm1:
                            if st.button("✅ 保存进度并退出", type="primary", use_container_width=True):
                                # 保存进度
                                if st.session_state.current_bank_id and st.session_state.practice_mode:
                                    total_questions = 0
                                    if st.session_state.random_mode:
                                        total_questions = len(st.session_state.random_indices)
                                    elif hasattr(st.session_state,
                                                 'quiz_queue_indices') and st.session_state.quiz_queue_indices:
                                        total_questions = len(st.session_state.quiz_queue_indices)
                                    else:
                                        total_questions = len(st.session_state.data)

                                    save_study_progress(
                                        bank_id=st.session_state.current_bank_id,
                                        practice_mode=st.session_state.practice_mode,
                                        current_index=st.session_state.current_index,
                                        question_results=st.session_state.question_results,
                                        total_questions=total_questions,
                                        is_completed=False
                                    )
                                    st.success("进度已保存")

                                # 退出刷题
                                st.session_state.quiz_active = False
                                st.session_state.quiz_completed = False
                                st.session_state.show_exit_confirm = False
                                restore_original_data()
                                st.rerun()

                        with col_confirm2:
                            if st.button("❌ 不保存直接退出", type="secondary", use_container_width=True):
                                # 不保存进度，直接退出
                                st.session_state.quiz_active = False
                                st.session_state.quiz_completed = False
                                st.session_state.show_exit_confirm = False
                                restore_original_data()
                                st.rerun()

                        with col_confirm3:
                            if st.button("↩️ 取消", use_container_width=True):
                                st.session_state.show_exit_confirm = False
                                st.rerun()
            else:
                st.divider()

                is_correct = False
                correct_ans = str(row['答案']).strip()
                user_ans = st.session_state.user_answer

                if q_type == '多选题':
                    is_correct = (''.join(sorted(str(user_ans))) == ''.join(sorted(correct_ans)))
                else:
                    is_correct = (str(user_ans).upper() == correct_ans.upper())

                if is_correct:
                    st.success("🎉 **回答正确！**")
                else:
                    if st.session_state.auto_timeout:
                        st.error("⏰ **时间到！**")
                    else:
                        st.error("❌ **回答错误**")

                    st.markdown(f"**你的答案:** {user_ans}")
                    st.markdown(f"**正确答案:** {correct_ans}")

                explanation = row.get('解析', '').strip()
                if explanation:
                    with st.expander("📝 查看解析", expanded=True):
                        st.info(explanation)

                if st.session_state.review_mode and '_db_id' in row:
                    if st.button("✅ 已掌握，移出错题本"):
                        if delete_wrong_question(row['_db_id']):
                            st.success("已从错题本移除")
                            time.sleep(1)
                            st.rerun()

                col_prev, col_next, col_end = st.columns([1, 2, 1])

                with col_prev:
                    if st.session_state.current_index > 0:
                        if st.button("⬅️ 上一题", type="secondary", use_container_width=True):
                            st.session_state.current_index -= 1
                            st.session_state.show_result = False
                            st.session_state.user_answer = None
                            st.session_state.auto_timeout = False
                            start_question_timer()
                            st.rerun()

                with col_next:
                    if st.session_state.current_index < total_q - 1:
                        if st.button("➡️ 下一题", type="primary", use_container_width=True):
                            st.session_state.current_index += 1
                            st.session_state.show_result = False
                            st.session_state.user_answer = None
                            st.session_state.auto_timeout = False
                            start_question_timer()
                            st.rerun()
                    else:
                        if st.button("🏁 完成测验", type="primary", use_container_width=True):
                            st.session_state.quiz_completed = True
                            st.rerun()

                with col_end:
                    if st.button("🏁 提前结束", type="secondary", key="early_exit_btn",use_container_width=True):
                        st.session_state.show_exit_confirm = True

                    # 添加确认对话框逻辑
                    if st.session_state.get('show_exit_confirm', False):
                        st.warning("⚠️ 确认提前结束答题吗？")

                        col_confirm1, col_confirm2, col_confirm3 = st.columns(3)

                        with col_confirm1:
                            if st.button("✅ 保存进度并退出", type="primary", use_container_width=True):
                                # 保存进度
                                if st.session_state.current_bank_id and st.session_state.practice_mode:
                                    total_questions = 0
                                    if st.session_state.random_mode:
                                        total_questions = len(st.session_state.random_indices)
                                    elif hasattr(st.session_state,
                                                 'quiz_queue_indices') and st.session_state.quiz_queue_indices:
                                        total_questions = len(st.session_state.quiz_queue_indices)
                                    else:
                                        total_questions = len(st.session_state.data)

                                    save_study_progress(
                                        bank_id=st.session_state.current_bank_id,
                                        practice_mode=st.session_state.practice_mode,
                                        current_index=st.session_state.current_index,
                                        question_results=st.session_state.question_results,
                                        total_questions=total_questions,
                                        is_completed=False
                                    )
                                    st.success("进度已保存")

                                # 退出刷题
                                st.session_state.quiz_active = False
                                st.session_state.quiz_completed = False
                                st.session_state.show_exit_confirm = False
                                restore_original_data()
                                st.rerun()

                        with col_confirm2:
                            if st.button("❌ 不保存直接退出", type="secondary", use_container_width=True):
                                # 不保存进度，直接退出
                                st.session_state.quiz_active = False
                                st.session_state.quiz_completed = False
                                st.session_state.show_exit_confirm = False
                                restore_original_data()
                                st.rerun()

                        with col_confirm3:
                            if st.button("↩️ 取消", use_container_width=True):
                                st.session_state.show_exit_confirm = False
                                st.rerun()

# 普通页面模式
else:
    if st.session_state.current_page == 'dashboard':
        render_dashboard()
    elif st.session_state.current_page == 'import':
        render_import_page()
    elif st.session_state.current_page == 'banks':
        render_bank_management()
    elif st.session_state.current_page == 'practice':
        render_practice_page()
    elif st.session_state.current_page == 'progress':
        render_progress_management()
    elif st.session_state.current_page == 'wrong_book':
        render_wrong_book_page()
    elif st.session_state.current_page == 'stats':
        render_stats_page()

# 页脚
st.markdown("---")
st.caption("智能刷题系统 Pro v3.7 | © 2024 | 技术支持: AI Assistant | 已修复键盘控制和表格宽度问题")