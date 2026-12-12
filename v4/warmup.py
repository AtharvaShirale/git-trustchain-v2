"""Run or resume the single 10,000-round Version 4 warm-up."""
import argparse
import json
import os

os.environ.setdefault('OMP_NUM_THREADS','1')
import numpy as np

from core.engine import BankConfig, BankState
from core.retraining import training_inputs


def generated_payment(index, target_rounds, seed, config):
    rng = np.random.default_rng(np.random.SeedSequence([seed,index]))
    target = config.target_company_id
    others = np.delete(np.arange(config.n_companies),target)
    if target_rounds[index]:
        parties = rng.permutation([target,rng.choice(others)])
        invalid_rate = config.p_invalid_company7
    else:
        parties = rng.choice(others,size=2,replace=False)
        invalid_rate = config.p_invalid_general
    amount = int(rng.integers(config.min_amount,config.max_amount+1))
    return int(parties[0]),int(parties[1]),amount,int(rng.integers(2**31)),bool(rng.random()>=invalid_rate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--initial-balance',type=float,required=True)
    parser.add_argument('--account-seven-percent',type=float,required=True)
    parser.add_argument('--seed',type=int,default=20260205)
    parser.add_argument('--database',help='Defaults to the same database as the UI')
    args = parser.parse_args()
    if not np.isfinite(args.initial_balance) or args.initial_balance<0 or not 0<=args.account_seven_percent<=100 or args.seed<0:
        parser.error('Provide a nonnegative starting balance and seed, and a percentage between 0 and 100.')
    bank = BankState(database=args.database,bank_cfg=BankConfig(initial_balance=args.initial_balance))
    try:
        bank.initialize()
        setup = json.dumps(dict(seed=args.seed,percent=args.account_seven_percent),sort_keys=True)
        bank.db.execute('BEGIN IMMEDIATE')
        try:
            prior = bank.db.execute("SELECT value FROM settings WHERE key='warmup'").fetchone()
            if prior and prior[0]!=setup:
                raise ValueError('The saved warm-up uses different settings.')
            if not prior and bank.db.execute('SELECT count(*) FROM rounds').fetchone()[0]:
                raise ValueError('Choose a fresh experiment database for the one-time warm-up.')
            bank._sync()
            if bank.at >= 10000:
                print('The warm-up already completed. The saved experiment is ready to continue.')
                bank.db.rollback()
                return
            training_inputs()
            bank.db.execute("INSERT OR IGNORE INTO settings VALUES('warmup',?)",(setup,))
            bank.db.commit()
        except BaseException:
            bank.db.rollback()
            raise
        target_rounds = np.zeros(10000,dtype=bool)
        rng = np.random.default_rng(args.seed)
        target_rounds[rng.choice(10000,round(10000*args.account_seven_percent/100),replace=False)] = True
        for index in range(bank.at,10000):
            sender,receiver,amount,seed,valid = generated_payment(index,target_rounds,args.seed,bank.bank_cfg)
            bank.run_transaction(sender,receiver,amount,seed,proposal_valid=valid,phase='warmup',
                                 expected_round=index+1,details=False)
            if bank.at % 100 == 0:
                print(f'{bank.at}/10000',flush=True)
        results = bank.db.execute("""SELECT json_extract(summary,'$.traditional.outcome_label'),
            json_extract(summary,'$.trustchain.outcome_label'),COUNT(*) FROM rounds
            WHERE phase='warmup' GROUP BY 1,2""").fetchall()
        print(json.dumps(dict(rounds=10000,seed=args.seed,outcomes=results)))
    finally:
        bank.close()


if __name__ == '__main__':
    main()
