import os
from flask import Flask, render_template, request, redirect, url_for, session, flash
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.config['SECRET_KEY'] = 'squadsplit-super-secret-key-123'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///squad.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

# ==================== DATABASE MODELS ====================

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    squad_id = db.Column(db.Integer, db.ForeignKey('squad.id'), nullable=True)
    statuses = db.relationship('UserExpenseStatus', backref='user', lazy=True)

class Squad(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    invite_code = db.Column(db.String(10), unique=True, nullable=False)
    members = db.relationship('User', backref='squad', lazy=True)
    expenses = db.relationship('Expense', backref='squad', lazy=True)

class Expense(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    description = db.Column(db.String(200), nullable=False)
    total_amount = db.Column(db.Float, nullable=False)
    per_person_amount = db.Column(db.Float, nullable=False)
    category = db.Column(db.String(50), nullable=False)
    squad_id = db.Column(db.Integer, db.ForeignKey('squad.id'), nullable=False)
    statuses = db.relationship('UserExpenseStatus', backref='expense', cascade="all, delete-orphan", lazy=True)

class UserExpenseStatus(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    expense_id = db.Column(db.Integer, db.ForeignKey('expense.id'), nullable=False)
    amount_paid = db.Column(db.Float, default=0.0) # Track exactly how much they manually paid
    is_paid = db.Column(db.Boolean, default=False)

with app.app_context():
    db.create_all()

# ==================== ROUTES & LOGIC ====================

@app.route('/')
def home():
    if 'user_id' not in session:
        return redirect(url_for('login'))
        
    current_user = db.session.get(User, session['user_id'])
    if not current_user or not current_user.squad_id:
        return render_template('squad_setup.html', name=current_user.name if current_user else "User")
        
    squad = db.session.get(Squad, current_user.squad_id)
    
    # Calculate what is still left to pay (Per person share - whatever amount they already paid)
    unpaid_summary = {m.name: 0.0 for m in squad.members}
    for member in squad.members:
        for status in member.statuses:
            if not status.is_paid:
                remaining = status.expense.per_person_amount - status.amount_paid
                if remaining > 0:
                    unpaid_summary[member.name] += remaining

    # Pass specific ledger statuses to the UI
    user_status_book = {status.expense_id: status for status in current_user.statuses}
        
    return render_template('index.html', 
                           user=current_user, 
                           squad=squad, 
                           expenses=squad.expenses, 
                           unpaid_summary=unpaid_summary,
                           user_status_book=user_status_book)

@app.route('/add', methods=['POST'])
def add_expense():
    current_user = db.session.get(User, session['user_id'])
    description = request.form.get('description')
    amount = float(request.form.get('amount'))
    category = request.form.get('category')
    
    squad = db.session.get(Squad, current_user.squad_id)
    num_members = len(squad.members)
    
    if description and amount > 0 and num_members > 0:
        per_person = amount / num_members
        new_exp = Expense(description=description, total_amount=amount, per_person_amount=per_person, category=category, squad_id=squad.id)
        db.session.add(new_exp)
        db.session.commit()
        
        for member in squad.members:
            status = UserExpenseStatus(user_id=member.id, expense_id=new_exp.id, is_paid=False, amount_paid=0.0)
            db.session.add(status)
        db.session.commit()
        
    return redirect(url_for('home'))

# Upgraded route to handle manual payment amounts
@app.route('/settle/<int:expense_id>', methods=['POST'])
def settle_expense(expense_id):
    if 'user_id' not in session:
        return redirect(url_for('login'))
        
    status = UserExpenseStatus.query.filter_by(user_id=session['user_id'], expense_id=expense_id).first()
    if status:
        mode = request.form.get('mode')
        if mode == 'full':
            status.amount_paid = status.expense.per_person_amount
            status.is_paid = True
        elif mode == 'custom':
            custom_amount = float(request.form.get('custom_amount', 0))
            status.amount_paid += custom_amount
            # If they met or exceeded their share, mark it fully paid
            if status.amount_paid >= status.expense.per_person_amount:
                status.is_paid = True
        elif mode == 'reset':
            status.amount_paid = 0.0
            status.is_paid = False
            
        db.session.commit()
    return redirect(url_for('home'))

# BRAND NEW: One click to settle all outstanding balances for the current user
@app.route('/settle-all')
def settle_all():
    if 'user_id' not in session:
        return redirect(url_for('login'))
        
    current_user = db.session.get(User, session['user_id'])
    for status in current_user.statuses:
        if not status.is_paid:
            status.amount_paid = status.expense.per_person_amount
            status.is_paid = True
            
    db.session.commit()
    return redirect(url_for('home'))

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        name = request.form.get('name')
        email = request.form.get('email')
        password = request.form.get('password')
        
        if User.query.filter_by(email=email).first():
            return redirect(url_for('signup'))
            
        hashed_pw = generate_password_hash(password, method='scrypt')
        new_user = User(name=name, email=email, password=hashed_pw)
        db.session.add(new_user)
        db.session.commit()
        
        session['user_id'] = new_user.id
        return redirect(url_for('home'))
    return render_template('signup.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')
        user = User.query.filter_by(email=email).first()
        
        if user and check_password_hash(user.password, password):
            session['user_id'] = user.id
            return redirect(url_for('home'))
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.pop('user_id', None)
    return redirect(url_for('login'))

@app.route('/create-squad', methods=['POST'])
def create_squad():
    squad_name = request.form.get('squad_name')
    import random, string
    code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
    
    new_squad = Squad(name=squad_name, invite_code=code)
    db.session.add(new_squad)
    db.session.commit()
    
    user = db.session.get(User, session['user_id'])
    user.squad_id = new_squad.id
    db.session.commit()
    return redirect(url_for('home'))

@app.route('/join-squad', methods=['POST'])
def join_squad():
    code = request.form.get('invite_code').strip().upper()
    squad = Squad.query.filter_by(invite_code=code).first()
    
    if squad:
        user = db.session.get(User, session['user_id'])
        user.squad_id = squad.id
        db.session.commit()
    return redirect(url_for('home'))

@app.route('/clear')
def clear_all():
    user = db.session.get(User, session['user_id'])
    Expense.query.filter_by(squad_id=user.squad_id).delete()
    db.session.commit()
    return redirect(url_for('home'))

if __name__ == '__main__':
    app.run(debug=True)